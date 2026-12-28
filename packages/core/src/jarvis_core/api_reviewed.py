"""Shared description of the capabilities that follow preview -> proposals -> discard.

Geo, identity, plugins and developer expose the same HTTP shape, so each is described once, as data,
and ``local_api`` serves all of them with one code path. A new capability of this kind adds an entry
here and a service attribute on ``LocalApiServer``; capabilities with their own rules (other status
codes, extra parameters) keep their own route blocks.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class ReviewedRoutes:
    capability: str  # name registered with the runtime, also the URL segment: /v1/<capability>
    attribute: str  # attribute of LocalApiServer that holds the service
    discarded: str  # message returned by POST /discard
    received: str  # text of the turn that records a confirmation request
    fallback: str  # error message when the failure carries no safe text
    default_action: str | None = None  # action assumed by /preview when the payload has none
    extras: tuple[tuple[str, str, str], ...] = ()  # (url suffix, service method, payload key)

    @property
    def prefix(self) -> str:
        return f"/v1/{self.capability}"

    @property
    def error(self) -> str:
        return f"invalid_{self.capability}_review"

    @property
    def unavailable(self) -> str:
        return f"{self.capability}_unavailable"

    def suffixes(self) -> frozenset[str]:
        return frozenset({"preview", "proposals", "discard", *(extra[0] for extra in self.extras)})


# Order matters only for a project switch, which resets the services in this order.
REVIEWED = (
    ReviewedRoutes(
        "developer",
        "_developer",
        "Revisões do modo Desenvolvedor descartadas. Cópias já criadas não são removidas.",
        "Operação do modo Desenvolvedor revisada",
        "Revisão do modo Desenvolvedor indisponível ou expirada.",
    ),
    ReviewedRoutes(
        "plugins",
        "_plugins",
        "Revisões de plugins descartadas. Aprovações já gravadas não mudam.",
        "Operação de plugins revisada",
        "Revisão de plugins indisponível ou expirada.",
    ),
    ReviewedRoutes(
        "geo",
        "_geo",
        "Revisões do Olho de Deus descartadas. Os dados já consultados continuam na tela.",
        "Consulta do Olho de Deus revisada",
        "Revisão do Olho de Deus indisponível ou expirada.",
        default_action="refresh",
        extras=(("image", "image", "camera_id"),),
    ),
    ReviewedRoutes(
        "identity",
        "_identity",
        "Revisões da identidade descartadas. Nada foi alterado.",
        "Alteração de identidade revisada",
        "Revisão da identidade indisponível ou expirada.",
        default_action="save",
    ),
    ReviewedRoutes(
        "gguf",
        "_gguf",
        "Revisões de modelos GGUF descartadas; uma cópia em andamento foi cancelada e nada fica pela metade.",
        "Operação de modelos GGUF revisada",
        "Revisão de modelos GGUF indisponível ou expirada.",
        default_action="import",
    ),
    ReviewedRoutes(
        "llama_server",
        "_llama_server",
        "Revisões do servidor llama.cpp descartadas. Um servidor que já está rodando continua; use Parar.",
        "Início do servidor llama.cpp revisado",
        "Revisão do servidor llama.cpp indisponível ou expirada.",
        default_action="start",
        extras=(("stop", "stop", "reason"), ("forget", "forget_orphan", "reason")),
    ),
    ReviewedRoutes(
        "screen_time",
        "_screen_time",
        "Revisões do tempo de tela descartadas. Um registro que já está ligado continua; use Parar.",
        "Operação de tempo de tela revisada",
        "Revisão do tempo de tela indisponível ou expirada.",
        default_action="start",
        extras=(("stop", "stop", "reason"),),
    ),
    ReviewedRoutes(
        "agents",
        "_agents",
        "Revisões de agentes descartadas. Sessões já salvas permanecem como estão.",
        "Operação de agente revisado",
        "Revisão de agente indisponível ou expirada.",
        default_action="create_session",
        extras=(("cancel", "cancel_session", "session_id"),),
    ),
    ReviewedRoutes(
        "proactive",
        "_proactive",
        "Revisões proativas descartadas. Nenhuma sugestão foi executada.",
        "Sugestão proativa revisada",
        "Revisão proativa indisponível ou expirada.",
        default_action="apply_candidate",
    ),
    ReviewedRoutes(
        "learning",
        "_learning",
        "Revisões de aprendizado e plugins descartadas. Nada foi salvo nem executado.",
        "Proposta de aprendizado ou plugin revisada",
        "Revisão de aprendizado ou plugin indisponível ou expirada.",
        default_action="propose_preference",
        extras=(("suggest-plugins", "suggest_plugins", "goal"),),
    ),
)
REVIEWED = (
    *REVIEWED,
    ReviewedRoutes(
        "face_identity",
        "_face_identity",
        "Revisões da identificação facial descartadas. Nenhum modelo facial foi alterado.",
        "Operação de identificação facial revisada",
        "Revisão da identificação facial indisponível ou expirada.",
        default_action="enroll",
        extras=(("identify", "identify", "descriptor"),),
    ),
    ReviewedRoutes(
        "owner_voice",
        "_owner_voice",
        "Revisões da voz do dono descartadas. Nenhum cadastro foi alterado.",
        "Operação da voz do dono revisada",
        "Revisão da voz do dono indisponível ou expirada.",
        default_action="enroll",
        extras=(("verify", "verify", "embedding"),),
    ),
    ReviewedRoutes(
        "gmail_draft",
        "_gmail_draft",
        "Revisões de rascunho descartadas. Nenhum rascunho foi criado.",
        "Rascunho no Gmail revisado",
        "Revisão do rascunho indisponível ou expirada.",
        default_action="create",
        extras=(
            ("connect", "connect", "connection"),
            ("auth-url", "auth_url", "project_id"),
            ("cancel", "cancel", "project_id"),
            ("restore", "restore", "project_id"),
            ("disconnect", "disconnect", "project_id"),
        ),
    ),
    ReviewedRoutes(
        "app_update",
        "_app_update",
        "Revisões de atualização descartadas. Nenhum instalador foi iniciado.",
        "Atualização do aplicativo revisada",
        "Revisão da atualização indisponível ou expirada.",
        default_action="install",
    ),
    ReviewedRoutes(
        "legacy_import",
        "_legacy_import",
        "Revisões de importação do Jarvis 2.0 descartadas. Nada foi gravado.",
        "Importação do Jarvis 2.0 revisada",
        "Revisão da importação do Jarvis 2.0 indisponível ou expirada.",
        default_action="import",
    ),
    ReviewedRoutes(
        "documents",
        "_documents",
        "Revisões do índice de documentos descartadas. Nada foi indexado ou removido.",
        "Indexação local de documentos revisada",
        "Revisão de documentos indisponível ou expirada.",
        default_action="add_folder",
    ),
    ReviewedRoutes(
        "deep_research",
        "_deep_research",
        "Revisões de pesquisa profunda descartadas. Nenhum relatório foi consolidado.",
        "Pesquisa profunda local revisada",
        "Revisão de pesquisa profunda indisponível ou expirada.",
        default_action="research",
    ),
    ReviewedRoutes(
        "fact_extraction",
        "_fact_extractor",
        "Revisões de fatos extraídos descartadas. Nenhum fato foi gravado ou rejeitado.",
        "Fato extraído revisado",
        "Revisão de fato extraído indisponível ou expirada.",
        default_action="accept",
    ),
    ReviewedRoutes(
        "user_profile",
        "_user_profile",
        "Revisões do perfil do usuário descartadas. Nenhuma preferência foi salva.",
        "Alteração do perfil do usuário revisada",
        "Revisão do perfil do usuário indisponível ou expirada.",
        default_action="save",
    ),
    ReviewedRoutes(
        "connectors",
        "_connectors",
        "Revisões de conectores descartadas. Nenhum conector ou dado sincronizado mudou.",
        "Operação de conector somente leitura revisada",
        "Revisão de conector indisponível ou expirada.",
        default_action="register",
    ),
)
BY_PREFIX = {spec.prefix: spec for spec in REVIEWED}


def for_status(path: str) -> ReviewedRoutes | None:
    """The spec whose status route is exactly ``path`` (``GET /v1/<capability>``)."""
    return BY_PREFIX.get(path)


def for_post(path: str) -> ReviewedRoutes | None:
    """The spec that owns ``POST /v1/<capability>/<suffix>`` for one of its suffixes."""
    prefix, _, suffix = path.rpartition("/")
    spec = BY_PREFIX.get(prefix)
    return spec if spec is not None and suffix in spec.suffixes() else None
