"""Conectores Google Contatos e Google Tasks estritamente somente leitura (Fase 19.5).

- Escopos restritos a ``contacts.readonly`` e ``tasks.readonly`` (recusa escopos de escrita).
- Restringe endpoints a ``https://people.googleapis.com/...`` e
  ``https://tasks.googleapis.com/...`` via ``ssrf_guard.validate_public_https_url``.
- Tarefas externas são exibidas lado a lado com as tarefas locais via
  ``list_tasks_side_by_side(..., auto_merged=False)`` sem jamais gravar em ``LocalTaskExecutor``.
"""

from __future__ import annotations

from .connector_sync import ConnectorSyncEngine, ConnectorSyncError
from .prompt_injection import inspect_untrusted_text
from .secret_scanner import mask_secrets
from .ssrf_guard import SSRFError, validate_public_https_url

CONTACTS_READONLY_SCOPE = "https://www.googleapis.com/auth/contacts.readonly"
TASKS_READONLY_SCOPE = "https://www.googleapis.com/auth/tasks.readonly"
ALLOWED_GOOGLE_READONLY_SCOPES = frozenset(
    {
        CONTACTS_READONLY_SCOPE,
        TASKS_READONLY_SCOPE,
        "openid",
        "email",
        "profile",
    }
)


class GoogleContactsTasksError(ValueError):
    """Erro de validação, escopo ou sincronização em Google Contatos/Tasks."""


def validate_contacts_or_tasks_scopes(
    scopes: list[str] | tuple[str, ...] | set[str],
) -> list[str]:
    """Permite exclusivamente escopos de leitura para Google Contatos e Tasks."""
    if not isinstance(scopes, (list, tuple, set)) or not scopes:
        raise GoogleContactsTasksError("Informe escopos OAuth somente leitura.")
    cleaned = [str(s).strip() for s in scopes if isinstance(s, str) and s.strip()]
    if not any(s in {CONTACTS_READONLY_SCOPE, TASKS_READONLY_SCOPE} for s in cleaned):
        raise GoogleContactsTasksError(
            "Escopo obrigatório 'contacts.readonly' ou 'tasks.readonly' ausente."
        )
    disallowed = [s for s in cleaned if s not in ALLOWED_GOOGLE_READONLY_SCOPES]
    if disallowed:
        raise GoogleContactsTasksError(
            f"Escopo de escrita não permitido em Contatos/Tasks: {disallowed[0]}"
        )
    return cleaned


def validate_people_or_tasks_url(url: str) -> str:
    """Aceita somente URLs HTTPS em ``people.googleapis.com`` ou ``tasks.googleapis.com``."""
    try:
        canonical = validate_public_https_url(url)
    except SSRFError as exc:
        raise GoogleContactsTasksError(str(exc)) from exc
    if not (
        canonical.startswith("https://people.googleapis.com/")
        or canonical.startswith("https://tasks.googleapis.com/")
    ):
        raise GoogleContactsTasksError(
            "Somente endpoints https://people.googleapis.com/ ou "
            "https://tasks.googleapis.com/ são aceitos."
        )
    return canonical


def sync_google_contacts(
    engine: ConnectorSyncEngine,
    connector_id: str,
    fetch_page,
    *,
    max_pages: int = 10,
) -> dict:
    """Sincroniza contatos do Google People API usando ``syncToken`` / ``nextPageToken``."""
    conn_row = engine.get_connector(connector_id)
    if conn_row is None or conn_row["kind"] != "google_contacts":
        raise GoogleContactsTasksError("Conector google_contacts não encontrado.")

    def _adapter(cursor: str) -> dict:
        page = fetch_page(cursor)
        if not isinstance(page, dict):
            raise GoogleContactsTasksError("Resposta de página de contatos inválida.")
        raw = page.get("connections") if "connections" in page else page.get("items") or []
        if not isinstance(raw, list):
            raise GoogleContactsTasksError("Lista de contatos inválida.")
        normalized: list[dict] = []
        for entry in raw:
            if not isinstance(entry, dict):
                continue
            ext_id = str(entry.get("resourceName") or entry.get("id") or "").strip()[:160]
            if not ext_id:
                continue
            names = entry.get("names") or []
            display = (
                str(names[0].get("displayName") or "")
                if names and isinstance(names[0], dict)
                else str(entry.get("displayName") or ext_id)
            )
            emails = [
                str(e.get("value") or "")
                for e in (entry.get("emailAddresses") or [])
                if isinstance(e, dict) and e.get("value")
            ]
            phones = [
                str(p.get("value") or "")
                for p in (entry.get("phoneNumbers") or [])
                if isinstance(p, dict) and p.get("value")
            ]
            orgs = [
                str(o.get("name") or "")
                for o in (entry.get("organizations") or [])
                if isinstance(o, dict) and o.get("name")
            ]
            body = " | ".join(
                part
                for part in (
                    f"E-mail: {', '.join(emails)}" if emails else "",
                    f"Telefone: {', '.join(phones)}" if phones else "",
                    f"Organização: {', '.join(orgs)}" if orgs else "",
                )
                if part
            )
            masked_name, _ = mask_secrets(display, include_pii=False)
            masked_body, _ = mask_secrets(body, include_pii=False)
            inj = inspect_untrusted_text(f"{masked_name}\n{masked_body}", source="google_contacts")
            normalized.append(
                {
                    "external_id": ext_id,
                    "title": masked_name or ext_id,
                    "body_text": masked_body,
                    "author": emails[0] if emails else "",
                    "injection_suspicious": bool(inj["suspicious"]),
                    "untrusted_content": True,
                }
            )
        next_page = page.get("nextPageToken")
        sync_token = page.get("nextSyncToken")
        return {
            "items": normalized,
            "next_cursor": str(next_page or sync_token or cursor),
            "has_more": bool(next_page),
        }

    try:
        return engine.sync_pages(connector_id, _adapter, max_pages=max_pages)
    except ConnectorSyncError as exc:
        raise GoogleContactsTasksError(str(exc)) from exc


def sync_google_tasks(
    engine: ConnectorSyncEngine,
    connector_id: str,
    fetch_page,
    *,
    max_pages: int = 10,
) -> dict:
    """Sincroniza tarefas do Google Tasks API somente para visualização lado a lado."""
    conn_row = engine.get_connector(connector_id)
    if conn_row is None or conn_row["kind"] != "google_tasks":
        raise GoogleContactsTasksError("Conector google_tasks não encontrado.")

    def _adapter(cursor: str) -> dict:
        page = fetch_page(cursor)
        if not isinstance(page, dict):
            raise GoogleContactsTasksError("Resposta de página de tarefas inválida.")
        raw = page.get("items") or []
        if not isinstance(raw, list):
            raise GoogleContactsTasksError("Lista de tarefas Google inválida.")
        normalized: list[dict] = []
        for entry in raw:
            if not isinstance(entry, dict):
                continue
            ext_id = str(entry.get("id") or "").strip()[:160]
            if not ext_id:
                continue
            title = str(entry.get("title") or "")[:400]
            notes = str(entry.get("notes") or "")
            status = str(entry.get("status") or "needsAction")[:40]
            due = str(entry.get("due") or "")[:64]
            body = f"[{status}] {notes}".strip()
            masked_title, _ = mask_secrets(title, include_pii=False)
            masked_body, _ = mask_secrets(body, include_pii=False)
            inj = inspect_untrusted_text(f"{masked_title}\n{masked_body}", source="google_tasks")
            normalized.append(
                {
                    "external_id": ext_id,
                    "title": masked_title or ext_id,
                    "body_text": masked_body,
                    "author": status,
                    "source_url": str(entry.get("selfLink") or "")[:500],
                    "item_timestamp": due,
                    "injection_suspicious": bool(inj["suspicious"]),
                    "untrusted_content": True,
                }
            )
        next_page = page.get("nextPageToken")
        return {
            "items": normalized,
            "next_cursor": str(next_page or cursor),
            "has_more": bool(next_page),
        }

    try:
        return engine.sync_pages(connector_id, _adapter, max_pages=max_pages)
    except ConnectorSyncError as exc:
        raise GoogleContactsTasksError(str(exc)) from exc


def list_contacts(
    engine: ConnectorSyncEngine,
    *,
    connector_id: str | None = None,
    limit: int = 50,
) -> dict:
    """Lista contatos sincronizados marcando dado externo não confiável."""
    status = engine.status()
    targets = [
        c["id"]
        for c in status["connectors"]
        if c["kind"] == "google_contacts" and (not connector_id or c["id"] == connector_id)
    ]
    contacts: list[dict] = []
    for cid in targets:
        for item in engine.list_items(cid, limit=limit):
            contacts.append(
                {
                    "item_id": item["item_id"],
                    "connector_id": cid,
                    "external_id": item["external_id"],
                    "name": item["title"],
                    "details": item["body_text"],
                    "injection_suspicious": item["injection_suspicious"],
                    "untrusted_content": True,
                }
            )
            if len(contacts) >= limit:
                break
    return {
        "read_only": True,
        "contacts": contacts[:limit],
        "total": len(contacts[:limit]),
        "untrusted_content": True,
    }


def list_tasks_side_by_side(
    engine: ConnectorSyncEngine,
    local_tasks: list | tuple = (),
    *,
    connector_id: str | None = None,
    limit: int = 50,
) -> dict:
    """Retorna tarefas locais e tarefas externas do Google Tasks lado a lado sem mesclar."""
    status = engine.status()
    targets = [
        c["id"]
        for c in status["connectors"]
        if c["kind"] == "google_tasks" and (not connector_id or c["id"] == connector_id)
    ]
    external_tasks: list[dict] = []
    for cid in targets:
        for item in engine.list_items(cid, limit=limit):
            external_tasks.append(
                {
                    "item_id": item["item_id"],
                    "connector_id": cid,
                    "external_id": item["external_id"],
                    "title": item["title"],
                    "details": item["body_text"],
                    "status": item["author"],
                    "due": item["item_timestamp"],
                    "injection_suspicious": item["injection_suspicious"],
                    "untrusted_content": True,
                }
            )
            if len(external_tasks) >= limit:
                break

    normalized_local = []
    for t in local_tasks or ():
        if isinstance(t, dict):
            normalized_local.append(dict(t))
        else:
            normalized_local.append(
                {
                    "id": getattr(t, "id", ""),
                    "title": getattr(t, "title", ""),
                    "status": getattr(t, "status", "open"),
                    "due_date": getattr(t, "due_date", ""),
                }
            )

    return {
        "read_only": True,
        "auto_merged": False,
        "local_tasks": normalized_local[:limit],
        "external_tasks": external_tasks[:limit],
        "untrusted_content": True,
    }
