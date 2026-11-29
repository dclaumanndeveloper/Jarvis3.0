"""Catálogo agentskills.io, importação revisada, assinatura Ed25519 e benchmark (Fase 24.1-24.4).

- Converte manifestos Markdown (padrão agentskills.io) em rascunhos de plugin compatíveis com
  ``plugins.parse_manifest``, sem nunca executar nem importar código não confiável.
- Importação do GitHub, Hermes Agent ou OpenClaw exige revisão do código inteiro, varredura contra
  injeção de prompt/segredos, hash SHA-256 e confirmação de uso único ligada ao ``project_id``.
- Verificação de assinatura reutiliza ``ed25519.verify`` (RFC 8032, apenas chave pública).
- Benchmarks comparam linha de base vs execução com skill e registram ganho líquido por projeto.
"""

from __future__ import annotations

import hashlib
import json
import re
import secrets
import time
import urllib.error
import urllib.request
from pathlib import Path
from threading import Lock
from typing import Any, Callable
from urllib.parse import urlsplit

from . import ed25519, plugins
from .prompt_injection import inspect_untrusted_text
from .receipts import EffectState, ExecutionReceipt
from .secret_scanner import mask_secrets
from .ssrf_guard import SSRFError, validate_public_https_url

MAX_SKILLS = 100
MAX_BENCHMARKS = 100
MAX_BENCHMARK_CASES = 50
MAX_CODE_BYTES = 64 * 1024
MAX_FILES_PER_BUNDLE = 20
MAX_FRONTMATTER_LINES = 120
REVIEW_TTL_SECONDS = 300
CATALOG_FILE = "skills-catalog.json"

ALLOWED_SOURCES = frozenset({"agentskills", "github", "hermes", "openclaw"})
ALLOWED_GITHUB_HOSTS = frozenset({"github.com", "raw.githubusercontent.com", "api.github.com"})
ALLOWED_MANIFEST_KINDS = frozenset({"skill", "agent"})

_RISK_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("subprocess_or_shell", re.compile(r"\b(?:subprocess|os\.system|os\.popen)\b")),
    ("dynamic_exec", re.compile(r"\b(?:eval|exec|__import__|compile)\s*\(")),
    ("ctypes_native", re.compile(r"\bctypes\b")),
    ("network_client", re.compile(r"\b(?:urllib|socket|http\.client|requests|httpx)\b")),
)
_SLUG_RE = re.compile(r"[^a-z0-9_]+")


class SkillsCatalogError(ValueError):
    """Erro de validação, segurança, assinatura ou importação no catálogo de skills."""


def _now_iso() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def _normalize_identifier(raw: object, *, fallback: str = "skill_cmd") -> str:
    text = str(raw or "").strip().lower().replace("-", "_").replace(" ", "_")
    cleaned = _SLUG_RE.sub("_", text).strip("_")
    if not cleaned or not cleaned[0].isalpha():
        cleaned = f"{fallback}_{cleaned}" if cleaned else fallback
    return cleaned[:40]


def _default_fetcher(url: str, timeout_seconds: float = 10.0) -> str:
    validated = validate_public_https_url(url)
    host = (urlsplit(validated).hostname or "").lower()
    if host not in ALLOWED_GITHUB_HOSTS:
        raise SkillsCatalogError(f"Host remoto não autorizado para importação de skill: {host}")
    request = urllib.request.Request(
        validated,
        headers={"User-Agent": "Jarvis-Core/3.0"},
        method="GET",
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout_seconds) as response:
            raw = response.read(MAX_CODE_BYTES + 1)
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        raise SkillsCatalogError(f"Falha ao baixar skill: {exc}") from exc
    if len(raw) > MAX_CODE_BYTES:
        raise SkillsCatalogError("Skill remota excede o limite de 64 KiB.")
    return raw.decode("utf-8", errors="replace")


def _strip_quotes(text: str) -> str:
    val = text.strip()
    if len(val) >= 2 and val[0] == val[-1] and val[0] in {"'", '"'}:
        return val[1:-1]
    return val


def _parse_frontmatter(lines: list[str]) -> dict[str, Any]:
    meta: dict[str, Any] = {}
    current_list_key: str | None = None
    for raw_line in lines[:MAX_FRONTMATTER_LINES]:
        line = raw_line.rstrip()
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        stripped = line.lstrip()
        if stripped.startswith("- ") and current_list_key is not None:
            item = _strip_quotes(stripped[2:])
            lst = meta.setdefault(current_list_key, [])
            if isinstance(lst, list):
                lst.append(item)
            continue
        if ":" not in line:
            continue
        key, raw_val = line.split(":", 1)
        key_name = key.strip()
        val_text = raw_val.strip()
        if not val_text:
            meta[key_name] = []
            current_list_key = key_name
            continue
        current_list_key = None
        if val_text.startswith("[") and val_text.endswith("]"):
            inner = val_text[1:-1].strip()
            meta[key_name] = (
                [_strip_quotes(part) for part in inner.split(",") if part.strip()] if inner else []
            )
        else:
            meta[key_name] = _strip_quotes(val_text)
    return meta


def parse_agentskill_markdown(content: str) -> dict[str, Any]:
    """Faz o parsing seguro de um SKILL.md no padrão ``agentskills.io``."""
    if not isinstance(content, str) or not content.strip():
        raise SkillsCatalogError("Conteúdo SKILL.md vazio.")
    if len(content.encode("utf-8")) > MAX_CODE_BYTES:
        raise SkillsCatalogError("Arquivo SKILL.md excede 64 KiB.")

    normalized = content.replace("\r\n", "\n")
    lines = normalized.split("\n")
    meta: dict[str, Any] = {}
    body = normalized
    if lines and lines[0].strip() == "---":
        end_idx = None
        for idx in range(1, min(len(lines), MAX_FRONTMATTER_LINES + 2)):
            if lines[idx].strip() == "---":
                end_idx = idx
                break
        if end_idx is None:
            raise SkillsCatalogError("Frontmatter YAML sem delimitador de fechamento '---'.")
        meta = _parse_frontmatter(lines[1:end_idx])
        body = "\n".join(lines[end_idx + 1 :]).strip()

    raw_name = str(meta.get("name") or "").strip()
    if not raw_name:
        raise SkillsCatalogError("Frontmatter SKILL.md exige o campo 'name'.")
    description = str(meta.get("description") or raw_name).strip()[:300]
    version = str(meta.get("version") or "0.1.0").strip()[:20]
    author = str(meta.get("author") or "agentskills").strip()[:80]
    raw_perms = meta.get("permissions", [])
    if isinstance(raw_perms, str):
        raw_perms = [p.strip() for p in raw_perms.split(",") if p.strip()]
    permissions = sorted(
        {str(item).strip() for item in raw_perms if str(item).strip() in plugins.PERMISSIONS}
    )
    raw_inputs = meta.get("inputs", [])
    if isinstance(raw_inputs, str):
        raw_inputs = [p.strip() for p in raw_inputs.split(",") if p.strip()]
    inputs = [
        _normalize_identifier(item, fallback="arg")
        for item in raw_inputs
        if str(item).strip()
    ]
    inputs = list(dict.fromkeys(inputs))[: plugins.MAX_PARAMETERS]

    masked_body, _ = mask_secrets(body)
    masked_desc, _ = mask_secrets(description)
    masked_author, _ = mask_secrets(author)
    injection_report = inspect_untrusted_text(f"{description}\n{body}", source="agentskill")
    return {
        "name": _normalize_identifier(raw_name),
        "title": raw_name[:80],
        "version": version,
        "description": masked_desc,
        "author": masked_author,
        "permissions": permissions,
        "inputs": inputs,
        "instructions_preview": masked_body[:2000],
        "untrusted_content": True,
        "injection_warnings": list(injection_report["signals"]),
    }


def convert_skill_to_plugin_draft(skill: dict[str, Any]) -> str:
    """Converte ``agentskills.io`` em fonte Python revisável via ``plugins.parse_manifest``."""
    if not isinstance(skill, dict) or not skill.get("name"):
        raise SkillsCatalogError("Skill inválida para conversão em plugin.")
    cmd_name = _normalize_identifier(skill["name"])
    params = []
    for pname in list(skill.get("inputs") or [])[: plugins.MAX_PARAMETERS]:
        params.append(
            {
                "name": _normalize_identifier(pname, fallback="param"),
                "type": "str",
                "required": False,
                "description": "Entrada da skill convertida.",
            }
        )
    if not params:
        params.append(
            {
                "name": "query",
                "type": "str",
                "required": False,
                "description": "Entrada principal para execução revisada.",
            }
        )
    manifest = {
        "name": str(skill.get("title") or cmd_name)[:80],
        "version": str(skill.get("version") or "0.1.0")[:20],
        "description": str(skill.get("description") or cmd_name)[:300],
        "author": str(skill.get("author") or "agentskills")[:80],
        "permissions": [p for p in skill.get("permissions", []) if p in plugins.PERMISSIONS],
        "commands": [
            {
                "name": cmd_name,
                "description": str(skill.get("description") or cmd_name)[:300],
                "parameters": params,
            }
        ],
    }
    validated = plugins.validate_manifest(manifest)
    literal = json.dumps(validated, indent=4, ensure_ascii=False)
    # JSON booleans -> Python booleans for ast.literal_eval
    py_literal = (
        literal.replace(": true", ": True")
        .replace(": false", ": False")
        .replace(": null", ": None")
    )
    source = (
        '"""Rascunho de plugin gerado a partir de agentskills.io; revisão obrigatória."""\n\n'
        f"PLUGIN = {py_literal}\n\n\n"
        "def run(command, arguments, context):\n"
        '    return {"ok": True, "command": command, "requires_review": True}\n'
    )
    plugins.parse_manifest(source)
    return source


def canonical_manifest_bytes(manifest: dict[str, Any]) -> bytes:
    """Serializa manifesto de skill ou agente em JSON canônico determinístico."""
    if not isinstance(manifest, dict) or not manifest:
        raise SkillsCatalogError("Manifesto deve ser um objeto JSON não vazio.")
    cleaned = {k: v for k, v in manifest.items() if k != "signature"}
    return json.dumps(cleaned, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode(
        "utf-8"
    )


def verify_manifest_signature(
    manifest: dict[str, Any],
    public_key_hex: str,
    signature_hex: str,
    *,
    kind: str = "skill",
) -> dict[str, Any]:
    """Verifica assinatura Ed25519 (RFC 8032) reaproveitando ``jarvis_core.ed25519.verify``."""
    if kind not in ALLOWED_MANIFEST_KINDS:
        raise SkillsCatalogError("Tipo de manifesto inválido; use 'skill' ou 'agent'.")
    if not isinstance(public_key_hex, str) or not isinstance(signature_hex, str):
        raise SkillsCatalogError("Chave pública e assinatura devem ser hexadecimais.")
    try:
        public_key = bytes.fromhex(public_key_hex.strip())
        signature = bytes.fromhex(signature_hex.strip())
    except ValueError as exc:
        raise SkillsCatalogError("Chave pública ou assinatura hexadecimal malformada.") from exc
    if len(public_key) != 32 or len(signature) != 64:
        raise SkillsCatalogError(
            "Ed25519 exige 32 bytes de chave pública e 64 bytes de assinatura."
        )

    payload = canonical_manifest_bytes(manifest)
    manifest_sha256 = hashlib.sha256(payload).hexdigest()
    verified = ed25519.verify(public_key, payload, signature)
    return {
        "kind": kind,
        "verified": bool(verified),
        "algorithm": "Ed25519",
        "manifest_sha256": manifest_sha256,
        "public_key_sha256": hashlib.sha256(public_key).hexdigest(),
    }


def _inspect_code_files(files: dict[str, str]) -> tuple[list[dict[str, Any]], str]:
    if not isinstance(files, dict) or not files:
        raise SkillsCatalogError("Nenhum arquivo fornecido na importação da skill.")
    if len(files) > MAX_FILES_PER_BUNDLE:
        raise SkillsCatalogError(f"Limite de {MAX_FILES_PER_BUNDLE} arquivos por pacote excedido.")

    total_bytes = 0
    reviewed_files: list[dict[str, Any]] = []
    bundle_hasher = hashlib.sha256()

    for raw_rel, content in sorted(files.items()):
        rel = str(raw_rel or "").replace("\\", "/").lstrip("/")
        if not rel or ".." in Path(rel).parts or rel.startswith("/"):
            raise SkillsCatalogError(f"Caminho relativo inseguro no pacote: {raw_rel!r}")
        if not isinstance(content, str):
            raise SkillsCatalogError(f"Conteúdo do arquivo {rel!r} deve ser texto UTF-8.")
        encoded = content.encode("utf-8")
        total_bytes += len(encoded)
        if total_bytes > MAX_CODE_BYTES:
            raise SkillsCatalogError("Pacote de skill excede 64 KiB no total.")

        file_sha = hashlib.sha256(encoded).hexdigest()
        bundle_hasher.update(f"{rel}:{file_sha}\n".encode("utf-8"))
        masked_text, secret_findings = mask_secrets(content)
        inj = inspect_untrusted_text(content, source=f"skill:{rel}")
        risk_signals = [
            label for label, pat in _RISK_PATTERNS if pat.search(content) is not None
        ]
        reviewed_files.append(
            {
                "path": rel,
                "sha256": file_sha,
                "size_bytes": len(encoded),
                "risk_signals": risk_signals,
                "secret_findings": len(secret_findings),
                "injection_findings": [item["kind"] for item in inj["signals"]],
                "code_preview": masked_text,
            }
        )
    return reviewed_files, bundle_hasher.hexdigest()


class SkillsCatalogService:
    """Serviço persistente por projeto para catálogo, importação, assinatura e benchmark."""

    def __init__(
        self,
        data_dir: Path,
        *,
        fetcher: Callable[[str], str] | None = None,
    ) -> None:
        self._data_dir = Path(data_dir)
        self._path = self._data_dir / CATALOG_FILE
        self._fetcher = fetcher or _default_fetcher
        self._lock = Lock()
        self._pending: dict[str, dict[str, Any]] = {}

    def _load(self) -> dict[str, Any]:
        if not self._path.exists():
            return {"version": 1, "skills": [], "benchmarks": []}
        try:
            data = json.loads(self._path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return {"version": 1, "skills": [], "benchmarks": []}
        if not isinstance(data, dict):
            return {"version": 1, "skills": [], "benchmarks": []}
        return {
            "version": 1,
            "skills": list(data.get("skills") or []),
            "benchmarks": list(data.get("benchmarks") or []),
        }

    def _save(self, state: dict[str, Any]) -> None:
        self._data_dir.mkdir(parents=True, exist_ok=True)
        tmp = self._path.with_suffix(".tmp")
        tmp.write_text(json.dumps(state, indent=2, ensure_ascii=False), encoding="utf-8")
        tmp.replace(self._path)

    def reset_pending(self, project_id: str | None = None) -> None:
        """Descarta tokens de importação pendentes (ex.: troca de projeto)."""
        with self._lock:
            if project_id is None:
                self._pending.clear()
            else:
                for token in [
                    k for k, v in self._pending.items() if v.get("project_id") == project_id
                ]:
                    self._pending.pop(token, None)

    def list_catalog(self, project_id: str) -> dict[str, Any]:
        with self._lock:
            state = self._load()
        skills = [s for s in state["skills"] if s.get("project_id") == project_id]
        benchmarks = [b for b in state["benchmarks"] if b.get("project_id") == project_id]
        return {"project_id": project_id, "skills": skills, "benchmarks": benchmarks}

    def register_agentskill(self, project_id: str, markdown_content: str) -> dict[str, Any]:
        """Converte um ``SKILL.md`` agentskills.io em entrada revisada de plugin no catálogo."""
        if not project_id:
            raise SkillsCatalogError("project_id é obrigatório.")
        parsed = parse_agentskill_markdown(markdown_content)
        plugin_source = convert_skill_to_plugin_draft(parsed)
        draft_sha = hashlib.sha256(plugin_source.encode("utf-8")).hexdigest()
        entry = {
            "id": f"{parsed['name']}-{draft_sha[:8]}",
            "name": parsed["name"],
            "title": parsed["title"],
            "source": "agentskills",
            "version": parsed["version"],
            "description": parsed["description"],
            "author": parsed["author"],
            "permissions": parsed["permissions"],
            "plugin_draft": plugin_source,
            "plugin_sha256": draft_sha,
            "project_id": project_id,
            "untrusted_content": True,
            "injection_warnings": parsed["injection_warnings"],
            "created_at": _now_iso(),
        }
        with self._lock:
            state = self._load()
            skills = [
                s
                for s in state["skills"]
                if not (s.get("project_id") == project_id and s.get("name") == entry["name"])
            ]
            skills.append(entry)
            if len(skills) > MAX_SKILLS:
                skills = skills[-MAX_SKILLS:]
            state["skills"] = skills
            self._save(state)
        return entry

    def prepare_import(
        self,
        project_id: str,
        *,
        source: str,
        name: str = "",
        url: str | None = None,
        files: dict[str, str] | None = None,
    ) -> dict[str, Any]:
        """Prepara revisão do código inteiro para importação (GitHub, Hermes ou OpenClaw)."""
        if not project_id:
            raise SkillsCatalogError("project_id é obrigatório.")
        src = str(source or "").strip().lower()
        if src not in ALLOWED_SOURCES:
            raise SkillsCatalogError("Fonte inválida; use github, hermes, openclaw ou agentskills.")

        bundle_files: dict[str, str] = dict(files) if isinstance(files, dict) else {}
        validated_url = ""
        if url:
            try:
                validated_url = validate_public_https_url(url)
            except SSRFError as exc:
                raise SkillsCatalogError(f"URL bloqueada pela guarda SSRF: {exc}") from exc
            host = (urlsplit(validated_url).hostname or "").lower()
            if host not in ALLOWED_GITHUB_HOSTS:
                raise SkillsCatalogError(
                    f"Host remoto '{host}' fora da lista permitida para importação."
                )
            if not bundle_files:
                fetched = self._fetcher(validated_url)
                filename = Path(urlsplit(validated_url).path).name or "SKILL.md"
                bundle_files[filename] = fetched

        reviewed_files, bundle_sha256 = _inspect_code_files(bundle_files)
        skill_meta: dict[str, Any] | None = None
        if "SKILL.md" in bundle_files:
            skill_meta = parse_agentskill_markdown(bundle_files["SKILL.md"])
        skill_name = _normalize_identifier(
            name or (skill_meta["name"] if skill_meta else Path(reviewed_files[0]["path"]).stem)
        )
        draft_input = skill_meta or {
            "name": skill_name,
            "title": skill_name,
            "version": "0.1.0",
            "description": f"Skill importada de {src}",
            "author": src,
            "permissions": [],
            "inputs": ["query"],
        }
        plugin_draft = convert_skill_to_plugin_draft(draft_input)

        token = secrets.token_urlsafe(24)
        proposal = {
            "confirmation_token": token,
            "project_id": project_id,
            "source": src,
            "url": validated_url,
            "name": skill_name,
            "bundle_sha256": bundle_sha256,
            "files": reviewed_files,
            "plugin_draft": plugin_draft,
            "requires_full_code_review": True,
            "untrusted_content": True,
            "expires_at": time.monotonic() + REVIEW_TTL_SECONDS,
        }
        with self._lock:
            now = time.monotonic()
            for key in [k for k, v in self._pending.items() if v["expires_at"] <= now]:
                self._pending.pop(key, None)
            self._pending[token] = proposal

        return {k: v for k, v in proposal.items() if k != "expires_at"}

    def confirm_import(
        self,
        project_id: str,
        confirmation_token: str,
        *,
        bundle_sha256: str = "",
    ) -> dict[str, Any]:
        """Confirma a importação após revisão do código inteiro e emite ExecutionReceipt."""
        if not confirmation_token:
            raise SkillsCatalogError("confirmation_token é obrigatório.")
        with self._lock:
            proposal = self._pending.pop(confirmation_token, None)
            if proposal is None:
                raise SkillsCatalogError("Solicitação de importação não encontrada ou já usada.")
            if proposal["expires_at"] <= time.monotonic():
                raise SkillsCatalogError("Solicitação de importação expirada.")
            if proposal["project_id"] != project_id:
                raise SkillsCatalogError("Token de importação pertence a outro projeto.")
            if bundle_sha256 and bundle_sha256 != proposal["bundle_sha256"]:
                raise SkillsCatalogError("Hash SHA-256 do pacote não confere com a revisão.")

            entry = {
                "id": f"{proposal['name']}-{proposal['bundle_sha256'][:8]}",
                "name": proposal["name"],
                "title": proposal["name"],
                "source": proposal["source"],
                "url": proposal["url"],
                "bundle_sha256": proposal["bundle_sha256"],
                "files_count": len(proposal["files"]),
                "plugin_draft": proposal["plugin_draft"],
                "project_id": project_id,
                "untrusted_content": True,
                "created_at": _now_iso(),
            }
            state = self._load()
            skills = [
                s
                for s in state["skills"]
                if not (s.get("project_id") == project_id and s.get("name") == entry["name"])
            ]
            skills.append(entry)
            if len(skills) > MAX_SKILLS:
                skills = skills[-MAX_SKILLS:]
            state["skills"] = skills
            self._save(state)

        receipt = ExecutionReceipt(
            state=EffectState.CONFIRMED,
            message=f"Skill '{entry['name']}' importada de {entry['source']}.",
            evidence={
                "state_verified": True,
                "capability": "skills_catalog",
                "action": "import_skill",
                "target": entry["id"],
                "bundle_sha256": entry["bundle_sha256"],
            },
        )
        return {
            "skill": entry,
            "receipt": {
                "id": receipt.id,
                "state": str(receipt.state),
                "message": receipt.message,
                "evidence": dict(receipt.evidence),
            },
        }

    def record_benchmark(
        self,
        project_id: str,
        skill_name: str,
        cases: list[dict[str, Any]],
    ) -> dict[str, Any]:
        """Compara baseline vs com skill e registra o ganho líquido por projeto."""
        if not project_id:
            raise SkillsCatalogError("project_id é obrigatório.")
        norm_skill = _normalize_identifier(skill_name)
        if not isinstance(cases, list) or not cases or len(cases) > MAX_BENCHMARK_CASES:
            raise SkillsCatalogError(
                f"Benchmark exige entre 1 e {MAX_BENCHMARK_CASES} casos."
            )

        base_pass = 0
        skill_pass = 0
        base_score_sum = 0.0
        skill_score_sum = 0.0
        base_lat_sum = 0.0
        skill_lat_sum = 0.0
        base_steps_sum = 0
        skill_steps_sum = 0

        for idx, case in enumerate(cases):
            if not isinstance(case, dict):
                raise SkillsCatalogError(f"Caso #{idx + 1} inválido no benchmark.")
            base = case.get("baseline")
            with_skill = case.get("with_skill")
            if not isinstance(base, dict) or not isinstance(with_skill, dict):
                raise SkillsCatalogError(
                    f"Caso #{idx + 1} precisa de objetos 'baseline' e 'with_skill'."
                )
            base_pass += 1 if bool(base.get("passed")) else 0
            skill_pass += 1 if bool(with_skill.get("passed")) else 0
            base_score_sum += max(0.0, min(1.0, float(base.get("score", 0.0))))
            skill_score_sum += max(0.0, min(1.0, float(with_skill.get("score", 0.0))))
            base_lat_sum += max(0.0, float(base.get("latency_ms", 0.0)))
            skill_lat_sum += max(0.0, float(with_skill.get("latency_ms", 0.0)))
            base_steps_sum += max(0, int(base.get("steps", 0)))
            skill_steps_sum += max(0, int(with_skill.get("steps", 0)))

        count = len(cases)
        base_rate = base_pass / count
        skill_rate = skill_pass / count
        delta_pass = round(skill_rate - base_rate, 4)
        base_avg_score = round(base_score_sum / count, 4)
        skill_avg_score = round(skill_score_sum / count, 4)
        delta_score = round(skill_avg_score - base_avg_score, 4)
        delta_latency_ms = round((skill_lat_sum - base_lat_sum) / count, 2)
        delta_steps = round((skill_steps_sum - base_steps_sum) / count, 2)

        if delta_pass > 0 or (delta_pass == 0 and delta_score > 0.01):
            verdict = "improved"
        elif delta_pass < 0 or (delta_pass == 0 and delta_score < -0.01):
            verdict = "regressed"
        else:
            verdict = "neutral"

        record = {
            "id": secrets.token_hex(8),
            "project_id": project_id,
            "skill_name": norm_skill,
            "cases_count": count,
            "baseline_pass_rate": round(base_rate, 4),
            "with_skill_pass_rate": round(skill_rate, 4),
            "delta_pass_rate": delta_pass,
            "baseline_avg_score": base_avg_score,
            "with_skill_avg_score": skill_avg_score,
            "delta_score": delta_score,
            "delta_latency_ms": delta_latency_ms,
            "delta_steps": delta_steps,
            "verdict": verdict,
            "recorded_at": _now_iso(),
        }
        with self._lock:
            state = self._load()
            benchmarks = list(state["benchmarks"])
            benchmarks.append(record)
            if len(benchmarks) > MAX_BENCHMARKS:
                benchmarks = benchmarks[-MAX_BENCHMARKS:]
            state["benchmarks"] = benchmarks
            self._save(state)
        return record
