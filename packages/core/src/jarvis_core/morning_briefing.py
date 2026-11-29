"""Briefing matinal agendável com fontes conectadas e síntese local via Piper."""

from __future__ import annotations

import json
import math
import os
import secrets
import subprocess
import time
from copy import deepcopy
from datetime import datetime
from pathlib import Path
from threading import RLock
from zoneinfo import ZoneInfo

from . import external_briefing
from .feeds_connector import FeedsConnectorError, briefing_feed_digest
from .health_connectors import HealthConnectorError, combined_health_overview
from .prompt_injection import inspect_untrusted_text
from .scheduler import GenericScheduler
from .secret_scanner import mask_secrets
from .workouts import Workouts

FILE_NAME = "morning-briefings.json"
AUDIO_DIR = "morning-briefings"
VERSION = 1
MAX_FILE_BYTES = 524_288
MAX_ENTRIES = 30
ALL_SOURCES = ("email", "calendar", "health", "weather", "news")


class MorningBriefingError(ValueError):
    """Erro de validação, fonte ou persistência no briefing matinal."""


def _validate_zone(zone: object) -> ZoneInfo:
    if not isinstance(zone, str) or not 1 <= len(zone) <= 100:
        raise MorningBriefingError("Informe um fuso IANA válido.")
    try:
        return ZoneInfo(zone)
    except (ValueError, KeyError) as exc:
        raise MorningBriefingError("Fuso IANA inválido.") from exc


def _validate_sources(sources: object) -> list[str]:
    if sources is None:
        return list(ALL_SOURCES)
    if not isinstance(sources, (list, tuple, set)) or not sources:
        raise MorningBriefingError("Informe ao menos uma fonte válida.")
    picked: list[str] = []
    for item in sources:
        if not isinstance(item, str) or item not in ALL_SOURCES:
            raise MorningBriefingError(f"Fonte de briefing inválida: {item!r}")
        if item not in picked:
            picked.append(item)
    return picked


def _sanitize_line(raw: object, *, source: str, limit: int = 200) -> tuple[str, bool]:
    text = " ".join(str(raw or "").split())[:limit]
    masked, _ = mask_secrets(text, include_pii=False)
    inj = inspect_untrusted_text(masked, source=source)
    return masked, bool(inj["suspicious"])


class MorningBriefingService:
    """Agrega e-mail, agenda, saúde, clima e notícias localmente, com áudio opcional."""

    def __init__(
        self,
        data_dir: Path,
        *,
        connectors=None,
        agenda=None,
        calendars=None,
        clock=time.time,
        tts_runner=None,
    ) -> None:
        self.data_dir = Path(data_dir)
        if not self.data_dir.is_absolute():
            raise MorningBriefingError("Pasta do briefing matinal deve ser absoluta.")
        self.path = self.data_dir / FILE_NAME
        self.audio_dir = self.data_dir / AUDIO_DIR
        self._connectors = connectors
        self._agenda = agenda
        self._calendars = calendars
        self._clock = clock
        self._tts_runner = tts_runner
        self._lock = RLock()

    def _empty_state(self) -> dict:
        return {"version": VERSION, "entries": []}

    def _read(self) -> dict:
        if self.path.is_symlink():
            raise MorningBriefingError("Arquivo de briefings inválido.")
        if not self.path.exists():
            return self._empty_state()
        try:
            if self.path.stat().st_size > MAX_FILE_BYTES:
                raise MorningBriefingError("Histórico de briefings excede 512 KiB.")
            raw = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError, UnicodeDecodeError) as exc:
            raise MorningBriefingError("Histórico de briefings ilegível.") from exc
        if (
            not isinstance(raw, dict)
            or raw.get("version") != VERSION
            or not isinstance(raw.get("entries"), list)
        ):
            raise MorningBriefingError("Formato do histórico de briefings inválido.")
        return raw

    def _write(self, state: dict) -> None:
        encoded = json.dumps(state, ensure_ascii=False, allow_nan=False)
        if len(encoded.encode("utf-8")) > MAX_FILE_BYTES:
            raise MorningBriefingError("Histórico de briefings excede 512 KiB.")
        if self.path.is_symlink():
            raise MorningBriefingError("Arquivo de briefings inválido.")
        self.data_dir.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_name(f".{FILE_NAME}.{secrets.token_hex(6)}.tmp")
        try:
            with open(tmp, "x", encoding="utf-8") as stream:
                stream.write(encoded)
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(tmp, self.path)
        finally:
            try:
                tmp.unlink(missing_ok=True)
            except OSError:
                pass

    def _prune_audio(self, entries: list[dict]) -> None:
        if not self.audio_dir.exists() or self.audio_dir.is_symlink():
            return
        keep = {item.get("audio_path") for item in entries if item.get("audio_path")}
        for wav in self.audio_dir.glob("*.wav"):
            if wav.is_symlink():
                continue
            if str(wav) not in keep:
                try:
                    wav.unlink(missing_ok=True)
                except OSError:
                    pass

    def _collect_email(self) -> tuple[dict, bool, int]:
        if self._connectors is None:
            return {"status": "unavailable", "items": [], "lines": []}, False, 0
        status = self._connectors.status()
        targets = [
            c["id"]
            for c in status.get("connectors", [])
            if c.get("kind") in {"gmail", "outlook_mail"}
        ]
        if not targets:
            return {"status": "unavailable", "items": [], "lines": []}, False, 0
        items: list[dict] = []
        lines: list[str] = []
        warnings = 0
        for cid in targets:
            for entry in self._connectors.list_items(cid, limit=10):
                title, s1 = _sanitize_line(entry.get("title") or "(sem assunto)", source="email")
                sender, s2 = _sanitize_line(entry.get("author") or "desconhecido", source="email")
                suspicious = bool(entry.get("injection_suspicious")) or s1 or s2
                if suspicious:
                    warnings += 1
                items.append(
                    {"title": title, "author": sender, "injection_suspicious": suspicious}
                )
                lines.append(f"{title} — de {sender}")
                if len(items) >= 10:
                    break
        sec_status = "ok" if items else "empty"
        return (
            {"status": sec_status, "items": items, "lines": lines},
            bool(items),
            warnings,
        )

    def _collect_calendar(self, now: float, zone: str) -> tuple[dict, bool]:
        local_lines: list[str] = []
        ext_lines: list[str] = []
        has_external = False
        has_any_source = False

        if self._agenda is not None:
            has_any_source = True
            snap = self._agenda.snapshot()
            for item in snap.get("items", []):
                if item.get("status") != "scheduled":
                    continue
                msg = str(item.get("spec", {}).get("message") or "").strip()
                due_iso = str(item.get("due_iso") or "")[:16]
                if msg:
                    local_lines.append(f"{due_iso}: {msg}")

        if self._calendars is not None:
            sources = self._calendars.briefing_sources()
            if sources:
                has_any_source = True
                report = external_briefing.build(sources, [], None, now=now, zone=zone)
                for src in report.get("calendars", []):
                    for ev in src.get("events", []):
                        title, _ = _sanitize_line(ev.get("title"), source="calendar")
                        ext_lines.append(f"{src.get('label', 'Calendário')}: {title}")
                        has_external = True

        all_lines = local_lines + ext_lines
        if not has_any_source:
            return {"status": "unavailable", "lines": []}, False
        return (
            {"status": "ok" if all_lines else "empty", "lines": all_lines[:15]},
            has_external,
        )

    def _collect_health(self) -> tuple[dict, bool, int]:
        local_workouts: list = []
        try:
            hist = Workouts(self.data_dir).history(0)
            if isinstance(hist, dict) and isinstance(hist.get("workouts"), list):
                local_workouts = hist["workouts"]
        except (OSError, ValueError):
            local_workouts = []

        if self._connectors is not None:
            try:
                overview = combined_health_overview(
                    self._connectors, local_workouts=local_workouts, limit=10
                )
            except HealthConnectorError:
                overview = {
                    "local_workouts": local_workouts[:10],
                    "oura_metrics": [],
                    "strava_activities": [],
                }
        else:
            overview = {
                "local_workouts": local_workouts[:10],
                "oura_metrics": [],
                "strava_activities": [],
            }

        lines: list[str] = []
        warnings = 0
        has_ext = False
        for w in overview["local_workouts"][:5]:
            if isinstance(w, dict):
                kind = w.get("kind") or w.get("type") or "treino"
                lines.append(f"Treino local: {kind}")
        for metric in overview["oura_metrics"][:5]:
            has_ext = True
            txt, inj = _sanitize_line(metric.get("title") or "Oura", source="oura")
            if inj or metric.get("injection_suspicious"):
                warnings += 1
            lines.append(f"Oura: {txt}")
        for act in overview["strava_activities"][:5]:
            has_ext = True
            txt, inj = _sanitize_line(act.get("title") or "Strava", source="strava")
            if inj or act.get("injection_suspicious"):
                warnings += 1
            lines.append(f"Strava: {txt}")

        if not lines and self._connectors is None:
            return {"status": "unavailable", "lines": []}, False, 0
        return (
            {"status": "ok" if lines else "empty", "lines": lines},
            has_ext,
            warnings,
        )

    def _collect_feeds(self) -> tuple[dict, dict, bool, int]:
        if self._connectors is None:
            empty_sec = {"status": "unavailable", "items": [], "lines": []}
            return empty_sec, deepcopy(empty_sec), False, 0
        status = self._connectors.status()
        if not any(c.get("kind") == "feeds" for c in status.get("connectors", [])):
            empty_sec = {"status": "unavailable", "items": [], "lines": []}
            return empty_sec, deepcopy(empty_sec), False, 0
        try:
            digest = briefing_feed_digest(self._connectors, limit=30)
        except FeedsConnectorError:
            empty_sec = {"status": "empty", "items": [], "lines": []}
            return empty_sec, deepcopy(empty_sec), False, 0

        weather_items: list[dict] = []
        weather_lines: list[str] = []
        news_items: list[dict] = []
        news_lines: list[str] = []
        warnings = 0
        for item in digest.get("items", []):
            is_weather = str(item.get("author") or "") == "weather" or str(
                item.get("external_id") or ""
            ).startswith("weather:")
            title, s1 = _sanitize_line(item.get("title"), source="feeds")
            body, s2 = _sanitize_line(item.get("body_text"), source="feeds", limit=240)
            suspicious = bool(item.get("injection_suspicious")) or s1 or s2
            if suspicious:
                warnings += 1
            entry = {"title": title, "body": body, "injection_suspicious": suspicious}
            if is_weather:
                weather_items.append(entry)
                weather_lines.append(body or title)
            else:
                news_items.append(entry)
                news_lines.append(title)

        w_sec = {
            "status": "ok" if weather_items else "empty",
            "items": weather_items[:10],
            "lines": weather_lines[:10],
        }
        n_sec = {
            "status": "ok" if news_items else "empty",
            "items": news_items[:15],
            "lines": news_lines[:15],
        }
        return w_sec, n_sec, bool(weather_items or news_items), warnings

    def _synthesize_piper(
        self,
        briefing_id: str,
        text: str,
        *,
        piper_cli: str,
        piper_model: str,
    ) -> tuple[str, str | None]:
        cli = piper_cli.strip() or os.environ.get("JARVIS_PIPER_CLI", "").strip()
        model = piper_model.strip() or os.environ.get("JARVIS_PIPER_MODEL", "").strip()
        if self.audio_dir.is_symlink():
            raise MorningBriefingError("Diretório de áudio inválido.")
        self.audio_dir.mkdir(parents=True, exist_ok=True)
        wav_path = self.audio_dir / f"{briefing_id}.wav"

        if self._tts_runner is not None:
            self._tts_runner(text, wav_path, cli, model)
            if wav_path.is_file():
                return "generated", str(wav_path)
            return "tts_failed", None

        if not cli or not model:
            return "tts_not_configured", None
        cli_path, model_path = Path(cli), Path(model)
        if (
            not cli_path.is_absolute()
            or not model_path.is_absolute()
            or cli_path.is_symlink()
            or model_path.is_symlink()
            or not cli_path.is_file()
            or not model_path.is_file()
        ):
            return "tts_not_configured", None
        try:
            subprocess.run(
                [str(cli_path), "--model", str(model_path), "--output_file", str(wav_path)],
                input=text.encode("utf-8"),
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=30,
                shell=False,
                check=True,
            )
        except (OSError, subprocess.SubprocessError):
            wav_path.unlink(missing_ok=True)
            return "tts_failed", None
        if wav_path.is_file():
            return "generated", str(wav_path)
        return "tts_failed", None

    def generate(
        self,
        *,
        zone: str = "UTC",
        sources: list[str] | tuple[str, ...] | set[str] | None = None,
        synthesize_audio: bool = False,
        piper_cli: str = "",
        piper_model: str = "",
        now: float | None = None,
    ) -> dict:
        """Gera briefing matinal usando apenas fontes locais/sincronizadas e salva histórico."""
        tz = _validate_zone(zone)
        picked = _validate_sources(sources)
        if now is None:
            current_now = float(self._clock())
        else:
            if (
                isinstance(now, bool)
                or not isinstance(now, (int, float))
                or not math.isfinite(now)
                or now < 0
            ):
                raise MorningBriefingError("Instante now inválido.")
            current_now = float(now)

        sections: dict[str, dict] = {}
        untrusted = False
        injection_warnings = 0

        if "email" in picked:
            sec, ext, warn = self._collect_email()
            sections["email"] = sec
            untrusted = untrusted or ext
            injection_warnings += warn
        if "calendar" in picked:
            sec, ext = self._collect_calendar(current_now, zone)
            sections["calendar"] = sec
            untrusted = untrusted or ext
        if "health" in picked:
            sec, ext, warn = self._collect_health()
            sections["health"] = sec
            untrusted = untrusted or ext
            injection_warnings += warn
        if "weather" in picked or "news" in picked:
            w_sec, n_sec, ext, warn = self._collect_feeds()
            if "weather" in picked:
                sections["weather"] = w_sec
            if "news" in picked:
                sections["news"] = n_sec
            if ext:
                untrusted = True
                injection_warnings += warn

        local_dt = datetime.fromtimestamp(current_now, tz)
        lines = [f"Briefing matinal ({local_dt.strftime('%d/%m/%Y %H:%M')} — {zone})"]
        labels = {
            "email": "E-mails",
            "calendar": "Agenda",
            "health": "Saúde",
            "weather": "Clima",
            "news": "Notícias",
        }
        for key in picked:
            sec = sections[key]
            sec_lines = sec.get("lines") or []
            if sec_lines:
                lines.append(f"{labels[key]}: " + "; ".join(sec_lines[:5]))
            elif sec.get("status") == "unavailable":
                lines.append(f"{labels[key]}: fonte não conectada.")
            else:
                lines.append(f"{labels[key]}: sem itens novos.")
        text = "\n".join(lines)

        briefing_id = secrets.token_hex(12)
        if synthesize_audio:
            audio_status, audio_path = self._synthesize_piper(
                briefing_id, text, piper_cli=piper_cli, piper_model=piper_model
            )
        else:
            audio_status, audio_path = "not_requested", None

        entry = {
            "id": briefing_id,
            "generated_at": current_now,
            "zone": zone,
            "sources_requested": picked,
            "sections": sections,
            "text": text,
            "audio_status": audio_status,
            "audio_path": audio_path,
            "untrusted_content": untrusted,
            "injection_warnings": injection_warnings,
            "network": False,
        }

        with self._lock:
            state = self._read()
            state["entries"].append(entry)
            if len(state["entries"]) > MAX_ENTRIES:
                state["entries"] = state["entries"][-MAX_ENTRIES:]
            self._write(state)
            self._prune_audio(state["entries"])

        return deepcopy(entry)

    def history(self, limit: int = 20) -> list[dict]:
        if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= MAX_ENTRIES:
            raise MorningBriefingError(f"limit deve estar entre 1 e {MAX_ENTRIES}.")
        with self._lock:
            entries = self._read()["entries"][-limit:]
            return deepcopy(list(reversed(entries)))

    def get(self, briefing_id: str) -> dict | None:
        if not isinstance(briefing_id, str) or not briefing_id:
            return None
        with self._lock:
            for item in self._read()["entries"]:
                if item.get("id") == briefing_id:
                    return deepcopy(item)
        return None

    def latest(self) -> dict | None:
        with self._lock:
            entries = self._read()["entries"]
            return deepcopy(entries[-1]) if entries else None

    def schedule_morning(
        self,
        scheduler: GenericScheduler,
        *,
        cron: str = "0 7 * * *",
        zone: str = "UTC",
        synthesize_audio: bool = False,
    ) -> dict:
        """Registra tarefa cron de briefing matinal no GenericScheduler."""
        return scheduler.create_task(
            "Briefing matinal",
            "cron",
            capability="morning_briefing",
            action="generate",
            cron=cron,
            zone=zone,
            parameters={"zone": zone, "synthesize_audio": bool(synthesize_audio)},
        )
