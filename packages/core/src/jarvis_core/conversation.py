"""Conversa local determinística, deliberadamente sem modelo ou ferramentas."""

from __future__ import annotations

import ast
from dataclasses import dataclass, field
from datetime import datetime
from enum import StrEnum
import math
from uuid import uuid4

from .capabilities import CapabilityRegistry


class ConversationRole(StrEnum):
    USER = "user"
    ASSISTANT = "assistant"


@dataclass(frozen=True, slots=True)
class ConversationMessage:
    turn_id: str
    role: ConversationRole
    content: str
    kind: str = "deterministic"
    id: str = field(default_factory=lambda: uuid4().hex)

    def __post_init__(self) -> None:
        if not isinstance(self.turn_id, str) or not self.turn_id or not isinstance(self.content, str) or not self.content.strip():
            raise ValueError("Mensagem de conversa inválida.")
        if len(self.content) > 10_000 or self.kind not in {"deterministic", "local_ai", "local_ai_context", "cloud_ai"}:
            raise ValueError("Mensagem de conversa excede o contrato local.")


class DeterministicResponder:
    """Responde a um conjunto pequeno de consultas sem inferência ou efeitos."""

    def __init__(self, capabilities: CapabilityRegistry, *, now: callable | None = None) -> None:
        self._capabilities = capabilities
        self._now = now or datetime.now

    def reply(self, text: str) -> str:
        query = text.casefold().strip()
        calculation = self._calculation(query)
        if calculation is not None:
            return f"Resultado local: {calculation}. {self._availability_note()}"
        if any(word in query for word in ("capability", "capabilities", "status", "diagnóstico", "diagnostico")):
            return f"Estado local: {self._capability_summary()}. {self._availability_note()}"
        if any(word in query for word in ("hora", "horas", "data")):
            return f"Agora é {self._now().strftime('%d/%m/%Y %H:%M')}. {self._availability_note()}"
        if any(word in query for word in ("ajuda", "help")):
            return f"Posso calcular expressões simples, informar status das capabilities, data e hora. {self._availability_note()}"
        if any(query.startswith(word) for word in ("oi", "olá", "ola", "bom dia", "boa tarde", "boa noite")):
            return f"Olá. {self._availability_note()}"
        return f"Recebi sua solicitação. {self._availability_note()}"

    def reply_with_kind(self, text: str) -> tuple[str, str]:
        return self.reply(text), "deterministic"

    def reply_with_context(self, text: str, _context: str) -> tuple[str, str]:
        """O modo determinístico deliberadamente não consome contexto livre."""
        return self.reply_with_kind(text)

    def _capability_summary(self) -> str:
        snapshot = self._capabilities.snapshot()
        if not snapshot:
            return "nenhuma capability foi registrada"
        return ", ".join(f"{item.name}: {item.state}" for item in snapshot)

    def _availability_note(self) -> str:
        return "IA e automações continuam desativadas; nenhuma ação externa foi executada."

    def _calculation(self, query: str) -> str | None:
        """Avalia somente aritmética literal, com limites contra abuso de CPU/memória."""
        expression = self._expression_from_query(query)
        if expression is None:
            return None
        try:
            value = _SafeArithmetic().evaluate(expression)
        except (ArithmeticError, SyntaxError, ValueError):
            return "não foi possível calcular essa expressão com segurança"
        return format(value, ".12g")

    @staticmethod
    def _expression_from_query(query: str) -> str | None:
        if query in {"raiz de pi", "raiz quadrada de pi", "sqrt(pi)"}:
            return "pi ** 0.5"
        for prefix in ("calcule ", "calcular ", "quanto é ", "quanto e "):
            if query.startswith(prefix):
                return query.removeprefix(prefix).replace(",", ".")
        # Bare expressions are convenient but remain constrained by the parser below.
        if query and all(character in "0123456789.+-*/%() pie" for character in query):
            return query.replace(" ", "").replace(",", ".")
        return None


class LocalAIResponder:
    """Usa inferência local somente para texto; falhas retornam ao modo seguro."""

    _DETERMINISTIC_QUERIES = ("calcule", "quanto é", "status", "capability", "hora", "data", "ajuda")

    _PAUSED = (
        "IA local pausada por falhas seguidas; respondo no modo determinístico e tento de novo "
        "em até {seconds} s, uma vez. "
    )

    def __init__(self, fallback: DeterministicResponder, client: object, *, breaker=None) -> None:
        self._fallback = fallback
        self._client = client
        # Optional enforced circuit breaker (see observability): while open, the model is not
        # called and the reply comes from the deterministic fallback, exactly as on a failure.
        self._breaker = breaker

    def reply_with_kind(self, text: str) -> tuple[str, str]:
        return self.reply_with_context(text, "")

    def reply_with_context(self, text: str, context: str) -> tuple[str, str]:
        if any(token in text.casefold() for token in self._DETERMINISTIC_QUERIES):
            return self._fallback.reply_with_kind(text)
        if self._breaker is not None and not self._breaker.allow():
            content, kind = self._fallback.reply_with_kind(text)
            notice = self._PAUSED.format(seconds=max(1, self._breaker.snapshot()["retry_in_s"]))
            return (notice + content)[:10_000], kind
        try:
            response = self._client.generate(text, context=context) if context else self._client.generate(text)  # type: ignore[attr-defined]
        except Exception:
            if self._breaker is not None:
                self._breaker.failure()
            return self._fallback.reply_with_kind(text)
        if self._breaker is not None:
            self._breaker.success()
        from .secret_scanner import mask_secrets

        masked_response, _ = mask_secrets(response, include_pii=False)
        return masked_response, "local_ai"

    def reply(self, text: str) -> str:
        return self.reply_with_kind(text)[0]


class _SafeArithmetic:
    """Interpretador AST sem atributos, chamadas, nomes arbitrários ou efeitos."""

    _MAX_INPUT = 120
    _MAX_ABSOLUTE = 10**100

    def evaluate(self, expression: str) -> float:
        if not expression or len(expression) > self._MAX_INPUT:
            raise ValueError("Expressão fora do limite.")
        tree = ast.parse(expression, mode="eval")
        value = self._node(tree.body)
        if not isinstance(value, (int, float)):
            raise ValueError("Resultado inválido.")
        if not math.isfinite(value) or abs(value) > self._MAX_ABSOLUTE:
            raise ValueError("Resultado fora do limite.")
        return value

    def _node(self, node: ast.AST) -> float:
        if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)) and not isinstance(node.value, bool):
            return float(node.value)
        if isinstance(node, ast.Name) and node.id in {"pi", "e"}:
            return math.pi if node.id == "pi" else math.e
        if isinstance(node, ast.UnaryOp) and isinstance(node.op, (ast.UAdd, ast.USub)):
            value = self._node(node.operand)
            return value if isinstance(node.op, ast.UAdd) else -value
        if isinstance(node, ast.BinOp) and isinstance(node.op, (ast.Add, ast.Sub, ast.Mult, ast.Div, ast.FloorDiv, ast.Mod, ast.Pow)):
            left, right = self._node(node.left), self._node(node.right)
            if isinstance(node.op, ast.Add):
                return left + right
            if isinstance(node.op, ast.Sub):
                return left - right
            if isinstance(node.op, ast.Mult):
                return left * right
            if isinstance(node.op, ast.Div):
                return left / right
            if isinstance(node.op, ast.FloorDiv):
                return left // right
            if isinstance(node.op, ast.Mod):
                return left % right
            if abs(right) > 1_000 or (abs(left) > 1 and abs(right) > 100):
                raise ValueError("Expoente fora do limite.")
            return left**right
        raise ValueError("Expressão não permitida.")
