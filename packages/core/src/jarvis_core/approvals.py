"""Aprovações de uso único vinculadas à proposta exibida para o usuário."""

from __future__ import annotations

from dataclasses import dataclass
from hashlib import sha256
import json
from secrets import compare_digest, token_urlsafe
from time import monotonic

from .turns import ActionProposal


class ApprovalError(ValueError):
    """A aprovação está ausente, expirou, foi alterada ou já foi consumida."""


def _proposal_digest(proposal: ActionProposal) -> str:
    payload = {
        "id": proposal.id,
        "capability": proposal.capability,
        "action": proposal.action,
        "parameters": dict(proposal.parameters),
        "summary": proposal.summary,
    }
    try:
        encoded = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()
    except (TypeError, ValueError) as exc:
        raise ValueError("Parâmetros da proposta devem ser serializáveis em JSON.") from exc
    return sha256(encoded).hexdigest()


@dataclass(frozen=True, slots=True)
class AuthorizedAction:
    """Prova efêmera de consentimento; o executor ainda deve validar sua policy."""

    proposal: ActionProposal
    approval_id: str


@dataclass(slots=True)
class _PendingApproval:
    digest: str
    proposal_digest: str
    expires_at: float
    consumed: bool = False


class ApprovalStore:
    """Armazena apenas hashes de tokens e consome consentimento uma única vez."""

    def __init__(self, *, ttl_s: float = 300.0, clock=monotonic) -> None:
        if isinstance(ttl_s, bool) or not isinstance(ttl_s, (int, float)) or not 1 <= ttl_s <= 3600:
            raise ValueError("TTL de aprovação deve estar entre 1 e 3600 segundos.")
        self._ttl_s = float(ttl_s)
        self._clock = clock
        self._pending: dict[str, _PendingApproval] = {}

    def issue(self, proposal: ActionProposal) -> tuple[str, str]:
        """Retorna ID e token em texto claro uma vez; nunca persiste o token."""
        approval_id, token = token_urlsafe(18), token_urlsafe(32)
        self._pending[approval_id] = _PendingApproval(
            digest=sha256(token.encode()).hexdigest(),
            proposal_digest=_proposal_digest(proposal),
            expires_at=self._clock() + self._ttl_s,
        )
        return approval_id, token

    def revoke(self, approval_id: str) -> None:
        self._pending.pop(approval_id, None)

    def confirm(self, proposal: ActionProposal, approval_id: str, token: str) -> AuthorizedAction:
        pending = self._pending.get(approval_id)
        if pending is None or pending.consumed or self._clock() > pending.expires_at:
            raise ApprovalError("Aprovação ausente, expirada ou já utilizada.")
        if not isinstance(token, str) or not compare_digest(pending.digest, sha256(token.encode()).hexdigest()):
            raise ApprovalError("Token de aprovação inválido.")
        # A token match does not authorize a modified preview.
        if not compare_digest(pending.proposal_digest, _proposal_digest(proposal)):
            raise ApprovalError("A proposta mudou; uma nova aprovação é necessária.")
        pending.consumed = True
        return AuthorizedAction(proposal=proposal, approval_id=approval_id)
