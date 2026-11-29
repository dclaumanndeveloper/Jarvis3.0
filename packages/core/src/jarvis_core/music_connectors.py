"""Conectores Spotify e Apple Music estritamente somente leitura (Fase 20.6).

- Escopos Spotify restritos a leitura de histórico e estado atual (recusa controle remoto ou
  modificação de playlists).
- Endpoints limitados a ``https://api.spotify.com/v1/...`` e
  ``https://api.music.apple.com/v1/...`` via ``ssrf_guard``.
- Registra faixas recentes e status "tocando agora" no ``ConnectorSyncEngine`` com
  ``untrusted_content: True`` e zero credenciais em disco.
"""

from __future__ import annotations

from .connector_sync import ConnectorSyncEngine, ConnectorSyncError
from .prompt_injection import inspect_untrusted_text
from .secret_scanner import mask_secrets
from .ssrf_guard import SSRFError, validate_public_https_url

ALLOWED_SPOTIFY_SCOPES = frozenset(
    {
        "user-read-recently-played",
        "user-read-currently-playing",
        "user-read-playback-state",
        "user-read-private",
    }
)


class MusicConnectorError(ValueError):
    """Erro de validação, escopo ou sincronização em conectores de música."""


def validate_spotify_scopes(scopes: list[str] | tuple[str, ...] | set[str]) -> list[str]:
    """Permite apenas escopos de leitura do Spotify; recusa controle ou escrita."""
    if not isinstance(scopes, (list, tuple, set)) or not scopes:
        raise MusicConnectorError("Informe escopos somente leitura do Spotify.")
    cleaned = [str(s).strip() for s in scopes if isinstance(s, str) and s.strip()]
    required_read = {
        "user-read-recently-played",
        "user-read-currently-playing",
        "user-read-playback-state",
    }
    if not any(s in required_read for s in cleaned):
        raise MusicConnectorError("Escopo de leitura de histórico/reprodução do Spotify ausente.")
    disallowed = [s for s in cleaned if s not in ALLOWED_SPOTIFY_SCOPES]
    if disallowed:
        raise MusicConnectorError(
            f"Escopo de controle ou escrita não permitido no Spotify: {disallowed[0]}"
        )
    return cleaned


def validate_music_url(url: str) -> str:
    """Aceita apenas URLs HTTPS em ``api.spotify.com/v1/`` ou ``api.music.apple.com/v1/``."""
    try:
        canonical = validate_public_https_url(url)
    except SSRFError as exc:
        raise MusicConnectorError(str(exc)) from exc
    if not (
        canonical.startswith("https://api.spotify.com/v1/")
        or canonical.startswith("https://api.music.apple.com/v1/")
    ):
        raise MusicConnectorError(
            "Somente endpoints https://api.spotify.com/v1/ ou "
            "https://api.music.apple.com/v1/ são aceitos."
        )
    return canonical


def sync_music_history(
    engine: ConnectorSyncEngine,
    connector_id: str,
    fetch_page,
    *,
    max_pages: int = 10,
) -> dict:
    """Sincroniza histórico recente e faixa atual de Spotify ou Apple Music."""
    conn_row = engine.get_connector(connector_id)
    if conn_row is None or conn_row["kind"] not in {"spotify", "apple_music"}:
        raise MusicConnectorError("Conector Spotify/Apple Music não encontrado.")
    kind = conn_row["kind"]

    def _adapter(cursor: str) -> dict:
        page = fetch_page(cursor)
        if not isinstance(page, dict):
            raise MusicConnectorError("Resposta da API de música inválida.")
        raw = page.get("tracks") if "tracks" in page else page.get("items") or []
        if not isinstance(raw, list):
            raise MusicConnectorError("Lista de faixas inválida.")
        normalized = []
        for entry in raw:
            if not isinstance(entry, dict):
                continue
            tid = str(entry.get("id") or "").strip()[:160]
            track_name = str(entry.get("title") or entry.get("name") or "").strip()[:240]
            artist = str(entry.get("artist") or "desconhecido")[:160]
            album = str(entry.get("album") or "")[:160]
            is_playing = bool(entry.get("is_playing", False))
            if not tid or not track_name:
                continue
            state_tag = "tocando agora" if is_playing else "reproduzida recentemente"
            body = f"{track_name} — {artist}" + (f" ({album})" if album else "")
            body = f"[{state_tag}] {body}"
            masked_title, _ = mask_secrets(track_name, include_pii=False)
            masked_body, _ = mask_secrets(body, include_pii=False)
            inj = inspect_untrusted_text(f"{masked_title}\n{masked_body}", source=kind)
            normalized.append(
                {
                    "external_id": tid,
                    "title": masked_title or tid,
                    "body_text": masked_body,
                    "author": artist,
                    "item_timestamp": str(entry.get("played_at") or "")[:64],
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
        raise MusicConnectorError(str(exc)) from exc


def music_snapshot(
    engine: ConnectorSyncEngine,
    connector_id: str,
    *,
    limit: int = 20,
) -> dict:
    """Retorna instantâneo somente leitura de histórico e faixa atual sincronizada."""
    conn_row = engine.get_connector(connector_id)
    if conn_row is None or conn_row["kind"] not in {"spotify", "apple_music"}:
        raise MusicConnectorError("Conector Spotify/Apple Music não encontrado.")
    items = engine.list_items(connector_id, limit=limit)
    now_playing = next(
        (item for item in items if "[tocando agora]" in item["body_text"]),
        None,
    )
    return {
        "connector_id": connector_id,
        "kind": conn_row["kind"],
        "read_only": True,
        "now_playing": now_playing,
        "recent_tracks": items,
        "total": len(items),
        "untrusted_content": True,
    }
