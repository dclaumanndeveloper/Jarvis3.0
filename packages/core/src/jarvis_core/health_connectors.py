"""Conectores de saúde e atividade física Oura e Strava somente leitura (Fase 20.7).

- Escopos restritos exclusivamente a leitura (``daily``, ``sleep``, ``readiness``, ``workout``,
  ``personal`` no Oura; ``read``, ``activity:read``, ``activity:read_all`` no Strava — recusa
  ``activity:write`` / ``profile:write``).
- Restringe endpoints a ``https://api.ouraring.com/v2/...`` e
  ``https://www.strava.com/api/v3/...`` via ``ssrf_guard``.
- Exibe métricas externas lado a lado com ``Workouts`` locais em
  ``combined_health_overview(..., auto_merged=False)``, nunca gravando no arquivo local de saúde.
"""

from __future__ import annotations

from .connector_sync import ConnectorSyncEngine, ConnectorSyncError
from .prompt_injection import inspect_untrusted_text
from .secret_scanner import mask_secrets
from .ssrf_guard import SSRFError, validate_public_https_url

ALLOWED_OURA_SCOPES = frozenset({"daily", "sleep", "readiness", "workout", "personal", "email"})
ALLOWED_STRAVA_SCOPES = frozenset(
    {"read", "activity:read", "activity:read_all", "profile:read_all"}
)


class HealthConnectorError(ValueError):
    """Erro de validação, escopo ou sincronização nos conectores de saúde."""


def validate_oura_scopes(scopes: list[str] | tuple[str, ...] | set[str]) -> list[str]:
    """Permite apenas escopos de leitura do Oura Ring."""
    if not isinstance(scopes, (list, tuple, set)) or not scopes:
        raise HealthConnectorError("Informe escopos somente leitura do Oura.")
    cleaned = [str(s).strip() for s in scopes if isinstance(s, str) and s.strip()]
    if not any(s in {"daily", "sleep", "readiness", "workout"} for s in cleaned):
        raise HealthConnectorError("Escopo de métricas de sono/prontidão do Oura ausente.")
    disallowed = [s for s in cleaned if s not in ALLOWED_OURA_SCOPES]
    if disallowed:
        raise HealthConnectorError(f"Escopo não permitido no Oura: {disallowed[0]}")
    return cleaned


def validate_strava_scopes(scopes: list[str] | tuple[str, ...] | set[str]) -> list[str]:
    """Permite apenas escopos de leitura do Strava; recusa escrita em atividades ou perfil."""
    if not isinstance(scopes, (list, tuple, set)) or not scopes:
        raise HealthConnectorError("Informe escopos somente leitura do Strava.")
    cleaned = [str(s).strip() for s in scopes if isinstance(s, str) and s.strip()]
    if not any(s in {"read", "activity:read", "activity:read_all"} for s in cleaned):
        raise HealthConnectorError("Escopo de leitura do Strava ausente.")
    disallowed = [s for s in cleaned if s not in ALLOWED_STRAVA_SCOPES]
    if disallowed:
        raise HealthConnectorError(
            f"Escopo de escrita não permitido no Strava: {disallowed[0]}"
        )
    return cleaned


def validate_health_api_url(url: str) -> str:
    """Aceita apenas URLs HTTPS em ``api.ouraring.com/v2/`` ou ``www.strava.com/api/v3/``."""
    try:
        canonical = validate_public_https_url(url)
    except SSRFError as exc:
        raise HealthConnectorError(str(exc)) from exc
    if not (
        canonical.startswith("https://api.ouraring.com/v2/")
        or canonical.startswith("https://www.strava.com/api/v3/")
    ):
        raise HealthConnectorError(
            "Somente endpoints https://api.ouraring.com/v2/ ou "
            "https://www.strava.com/api/v3/ são aceitos."
        )
    return canonical


def sync_oura_metrics(
    engine: ConnectorSyncEngine,
    connector_id: str,
    fetch_page,
    *,
    max_pages: int = 10,
) -> dict:
    """Sincroniza métricas de sono e prontidão do Oura em modo somente leitura."""
    conn_row = engine.get_connector(connector_id)
    if conn_row is None or conn_row["kind"] != "oura":
        raise HealthConnectorError("Conector Oura não encontrado.")

    def _adapter(cursor: str) -> dict:
        page = fetch_page(cursor)
        if not isinstance(page, dict):
            raise HealthConnectorError("Resposta Oura inválida.")
        raw = page.get("data") if "data" in page else page.get("items") or []
        if not isinstance(raw, list):
            raise HealthConnectorError("Lista de métricas Oura inválida.")
        normalized = []
        for entry in raw:
            if not isinstance(entry, dict):
                continue
            eid = str(entry.get("id") or entry.get("day") or "").strip()[:160]
            if not eid:
                continue
            day = str(entry.get("day") or "")[:32]
            score = entry.get("score")
            kind_label = str(entry.get("metric_kind") or "sono/prontidão")[:64]
            title = f"Oura {kind_label} ({day or eid})"
            body = f"Dia: {day} | Pontuação: {score} | Detalhes: {entry.get('summary', '')}".strip()
            masked_title, _ = mask_secrets(title, include_pii=False)
            masked_body, _ = mask_secrets(body, include_pii=False)
            inj = inspect_untrusted_text(f"{masked_title}\n{masked_body}", source="oura")
            normalized.append(
                {
                    "external_id": eid,
                    "title": masked_title,
                    "body_text": masked_body,
                    "author": "oura_ring",
                    "item_timestamp": day,
                    "injection_suspicious": bool(inj["suspicious"]),
                    "untrusted_content": True,
                }
            )
        next_tok = page.get("next_token") or page.get("next_cursor")
        return {
            "items": normalized,
            "next_cursor": str(next_tok or cursor),
            "has_more": bool(next_tok),
        }

    try:
        return {
            **engine.sync_pages(connector_id, _adapter, max_pages=max_pages),
            "read_only": True,
        }
    except ConnectorSyncError as exc:
        raise HealthConnectorError(str(exc)) from exc


def sync_strava_activities(
    engine: ConnectorSyncEngine,
    connector_id: str,
    fetch_page,
    *,
    max_pages: int = 10,
) -> dict:
    """Sincroniza treinos e atividades do Strava em modo somente leitura."""
    conn_row = engine.get_connector(connector_id)
    if conn_row is None or conn_row["kind"] != "strava":
        raise HealthConnectorError("Conector Strava não encontrado.")

    def _adapter(cursor: str) -> dict:
        page = fetch_page(cursor)
        if not isinstance(page, dict):
            raise HealthConnectorError("Resposta Strava inválida.")
        raw = page.get("activities") if "activities" in page else page.get("items") or []
        if not isinstance(raw, list):
            raise HealthConnectorError("Lista de atividades Strava inválida.")
        normalized = []
        for entry in raw:
            if not isinstance(entry, dict):
                continue
            aid = str(entry.get("id") or "").strip()[:160]
            if not aid:
                continue
            name = str(entry.get("name") or aid)[:240]
            sport = str(entry.get("type") or entry.get("sport_type") or "treino")[:64]
            dist_m = entry.get("distance_m", entry.get("distance", 0))
            moving_s = entry.get("moving_time_s", entry.get("moving_time", 0))
            body = f"[{sport}] {name} — distância {dist_m} m, duração {moving_s} s"
            masked_title, _ = mask_secrets(name, include_pii=False)
            masked_body, _ = mask_secrets(body, include_pii=False)
            inj = inspect_untrusted_text(f"{masked_title}\n{masked_body}", source="strava")
            normalized.append(
                {
                    "external_id": aid,
                    "title": masked_title or aid,
                    "body_text": masked_body,
                    "author": sport,
                    "item_timestamp": str(entry.get("start_date") or "")[:64],
                    "injection_suspicious": bool(inj["suspicious"]),
                    "untrusted_content": True,
                }
            )
        next_cur = page.get("next_cursor")
        return {
            "items": normalized,
            "next_cursor": str(next_cur or cursor),
            "has_more": bool(next_cur),
        }

    try:
        return {
            **engine.sync_pages(connector_id, _adapter, max_pages=max_pages),
            "read_only": True,
        }
    except ConnectorSyncError as exc:
        raise HealthConnectorError(str(exc)) from exc


def combined_health_overview(
    engine: ConnectorSyncEngine,
    *,
    local_workouts: list | tuple = (),
    limit: int = 30,
) -> dict:
    """Retorna métricas Oura/Strava lado a lado com os treinos locais, sem mesclar."""
    if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= 100:
        raise HealthConnectorError("limit deve ficar entre 1 e 100.")
    status = engine.status()
    oura_items: list[dict] = []
    strava_items: list[dict] = []
    for conn in status["connectors"]:
        if conn["kind"] == "oura":
            oura_items.extend(engine.list_items(conn["id"], limit=limit))
        elif conn["kind"] == "strava":
            strava_items.extend(engine.list_items(conn["id"], limit=limit))

    return {
        "read_only": True,
        "auto_merged": False,
        "local_workouts": list(local_workouts or ())[:limit],
        "oura_metrics": oura_items[:limit],
        "strava_activities": strava_items[:limit],
        "untrusted_content": True,
    }
