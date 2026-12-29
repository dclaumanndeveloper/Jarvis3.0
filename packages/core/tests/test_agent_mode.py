"""Modo agente opt-in com modelo falso; sem rede e sem chave real."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from jarvis_core.agent_mode import AgentMode, AgentModeError
from jarvis_core.autonomy import Autonomy
from jarvis_core.nvidia_cloud import DEFAULT_TOOL_MODEL
from jarvis_core.pilot import PilotError, PilotService


class FakeConsent:
    def __init__(self, tools=True):
        self.tools = tools

    def allowed(self, scope):
        return scope == "tools" and self.tools


class AgentModeTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name).resolve()
        self.calls = []

        def infer(state, messages, tools):
            self.calls.append(messages)
            if len(self.calls) == 1:
                return {
                    "content": "",
                    "tool_calls": [
                        {"id": "1", "name": "list_tasks", "arguments": {}},
                    ],
                }
            return {"content": "Você tem tarefas.", "tool_calls": []}

        def execute(name, arguments):
            return {"tasks": [{"id": "t1", "title": "Comprar pão"}], "tool": name}

        self.agent = AgentMode(
            self.root,
            autonomy=Autonomy(self.root),
            consent=FakeConsent(True),
            infer=infer,
            execute=execute,
        )

    def test_off_by_default_and_nvidia_tool_model(self) -> None:
        status = self.agent.status()
        self.assertFalse(status["enabled"])
        self.assertEqual(status["provider"], "nvidia")
        self.assertEqual(status["model"], DEFAULT_TOOL_MODEL)
        with self.assertRaises(AgentModeError):
            self.agent.run("liste tarefas")

    def test_loop_runs_read_tool_after_owner_request(self) -> None:
        self.agent.configure({"enabled": True})
        result = self.agent.run("o que tenho de tarefas?")
        self.assertIn("tarefas", result["reply"].casefold())
        self.assertEqual(result["rounds"][0]["tool"], "list_tasks")
        self.assertFalse(result["fallback"])

    def test_write_after_untrusted_read_needs_confirmation(self) -> None:
        def infer(state, messages, tools):
            if not any(m.get("role") == "tool" for m in messages):
                return {
                    "content": "",
                    "tool_calls": [{"id": "1", "name": "read_gmail", "arguments": {}}],
                }
            return {
                "content": "",
                "tool_calls": [
                    {"id": "2", "name": "create_note", "arguments": {"content": "x"}}
                ],
            }

        agent = AgentMode(
            self.root,
            autonomy=Autonomy(self.root),
            consent=FakeConsent(True),
            infer=infer,
            execute=lambda name, args: {"items": [{"title": "oi"}], "untrusted_content": True},
        )
        agent.configure({"enabled": True, "connector_snippets": True})
        result = agent.run("leia o e-mail e anote")
        self.assertTrue(result["pending"])
        self.assertEqual(result["pending"][0]["tool"], "create_note")

    def test_pilot_requires_approval_and_refuses_password(self) -> None:
        class Backend:
            def available(self):
                return True

            def cursor(self):
                return (10, 10)

            def list_windows(self):
                return [{"id": "42", "title": "Bloco de notas", "process": "notepad.exe"}]

            def foreground(self):
                return {"id": "42", "title": "Bloco de notas", "process": "notepad.exe"}

            def focus(self, window_id):
                return None

            def tree(self, window_id=None):
                return [{"name": "Senha", "role": "edit", "password": True, "x": 1, "y": 1}]

            def find(self, name, role, window_id=None):
                if not str(name or "").strip():
                    raise PilotError("nome vazio")
                return self.tree()[0]

            def click(self, node):
                raise AssertionError("não deve clicar")

            def type_text(self, node, text):
                raise AssertionError("não deve digitar")

            def move(self, node):
                pass

            def escape_pressed(self):
                return False

            def owner_moved(self, origin, cursor):
                return False

        pilot = PilotService(self.root, backend=Backend())
        proposed = pilot.propose("entrar")
        with self.assertRaises(PilotError):
            pilot.act(proposed["session_id"], "click", {"name": "Senha"})
        with self.assertRaises(PilotError):
            pilot.approve(proposed["session_id"], start=False)
        pilot.approve(proposed["session_id"], "42", start=False)
        with self.assertRaises(PilotError):
            pilot.act(proposed["session_id"], "type", {"name": "Senha", "text": "x"})
        pilot.stop()
