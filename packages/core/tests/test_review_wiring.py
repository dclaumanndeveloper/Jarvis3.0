"""Fiação real das correções do modo agente, Pilot, voz, rotina e reinício."""

from __future__ import annotations

import json
import tempfile
import unittest
import wave
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from jarvis_core.agenda import LocalAgenda
from jarvis_core.always_on_service import write_windows_launcher
from jarvis_core.autonomy import Autonomy
from jarvis_core.backups import LocalBackupService
from jarvis_core.capabilities import CapabilityRegistry, CapabilityState, CapabilityStatus
from jarvis_core.command_routines import fingerprint
from jarvis_core.conversation_commands import ConversationCommands
from jarvis_core.local_api import LocalApiServer
from jarvis_core.notes import LocalNoteExecutor
from jarvis_core.pilot import PilotError, PilotService, windows_input_size
from jarvis_core.productivity import ProductivityHub
from jarvis_core.runtime import CoreRuntime
from jarvis_core.scheduler_runtime import execute_scheduled
from jarvis_core.storage import SQLiteRuntimeStore
from jarvis_core.tasks import LocalTaskExecutor
from jarvis_core.telegram_voice import transcribe_local
from regression_helpers import OfflineCase


class FakePilotBackend:
    def __init__(self):
        self.pos = (10, 10)
        self.clicks = []
        self.esc = False
        self.windows = [
            {"id": "7", "title": "Calculadora", "process": "calc.exe"},
            {"id": "9", "title": "Jarvis", "process": "jarvis-desktop.exe"},
        ]
        self.nodes = [
            {"name": "Um", "role": "button", "password": False, "x": 40, "y": 40},
            {"name": "Enviar", "role": "button", "password": False, "x": 80, "y": 80},
        ]

    def available(self):
        return True

    def cursor(self):
        return self.pos

    def list_windows(self):
        return [item for item in self.windows if "jarvis" not in item["title"].casefold()]

    def foreground(self):
        return self.windows[0]

    def focus(self, window_id):
        if str(window_id) == "9":
            raise PilotError("janela Jarvis")

    def tree(self, window_id=None):
        return list(self.nodes)

    def find(self, name, role, window_id=None):
        wanted = str(name or "").strip().casefold()
        if not wanted:
            raise PilotError("Informe o nome do elemento. Nome vazio não escolhe o primeiro.")
        for node in self.nodes:
            if wanted in node["name"].casefold():
                return node
        raise PilotError("Elemento não encontrado na árvore de acessibilidade.")

    def click(self, node):
        self.clicks.append(node["name"])
        self.pos = (int(node["x"]), int(node["y"]))

    def type_text(self, node, text):
        self.click(node)

    def move(self, node):
        self.pos = (int(node["x"]), int(node["y"]))

    def escape_pressed(self):
        return self.esc

    def owner_moved(self, origin, cursor):
        return abs(cursor[0] - origin[0]) + abs(cursor[1] - origin[1]) >= 40


class ReviewWiringTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name).resolve()

    def test_input_layout_matches_win64(self) -> None:
        import ctypes

        if ctypes.sizeof(ctypes.c_void_p) == 8:
            self.assertEqual(windows_input_size(), 40)

    def test_pilot_run_updates_origin_and_ignores_caller_confirm(self) -> None:
        backend = FakePilotBackend()
        steps = [
            {"action": "click", "name": "Um"},
            {"action": "click", "name": "Enviar", "confirmed": True},
            {"done": True},
        ]

        def planner(goal, tree, history):
            return steps.pop(0)

        pilot = PilotService(self.root, backend=backend, planner=planner)
        proposed = pilot.propose("clicar um")
        with self.assertRaises(PilotError):
            pilot.select_window(proposed["session_id"], "9")
        pilot.approve(proposed["session_id"], "7", start=False)
        status = pilot.run(proposed["session_id"])
        self.assertEqual(backend.clicks, ["Um"])
        self.assertTrue(status["session"]["pending"])
        with self.assertRaises(PilotError):
            pilot.act(proposed["session_id"], "click", {"name": "", "confirmed": True})
        confirmed = pilot.confirm_pending(proposed["session_id"])
        self.assertEqual(confirmed["target"]["name"], "Enviar")
        self.assertEqual(backend.clicks, ["Um", "Enviar"])
        pilot.stop()

    def test_double_escape_is_sampled_between_actions(self) -> None:
        backend = FakePilotBackend()
        pilot = PilotService(self.root, backend=backend, planner=lambda *a: {"done": True})
        proposed = pilot.propose("nada")
        pilot.approve(proposed["session_id"], "7", start=False)
        backend.esc = True
        pilot.sample_escape()
        backend.esc = False
        pilot.sample_escape()
        backend.esc = True
        pilot.sample_escape()
        self.assertTrue(pilot.status()["session"]["stopped"])
        self.assertEqual(pilot.status()["session"]["reason"], "esc")

    def test_voice_uses_configured_engine_and_accepts_ogg(self) -> None:
        model = self.root / "fw-model"
        model.mkdir()
        (model / "model.bin").write_bytes(b"fake")
        (self.root / "voice-settings.json").write_text(
            json.dumps(
                {
                    "stt_engine": "faster_whisper",
                    "faster_whisper_model": str(model),
                    "faster_whisper_python": "",
                }
            ),
            encoding="utf-8",
        )
        ogg = self.root / "note.ogg"
        ogg.write_bytes(b"OggS" + b"\x00" * 20)
        wav = self.root / "note.wav"
        with wave.open(str(wav), "wb") as out:
            out.setnchannels(1)
            out.setsampwidth(2)
            out.setframerate(16000)
            out.writeframes(b"\x00\x00" * 160)

        import jarvis_core.telegram_voice as voice

        def fake_decode(source, dest):
            dest.write_bytes(wav.read_bytes())
            return True

        original_decode = voice._decode_with_av
        original_engine = voice._python_engine
        voice._decode_with_av = fake_decode
        voice._python_engine = lambda engine, audio, settings: "abre a agenda"
        self.addCleanup(lambda: setattr(voice, "_decode_with_av", original_decode))
        self.addCleanup(lambda: setattr(voice, "_python_engine", original_engine))
        text = transcribe_local(ogg, self.root)
        self.assertEqual(text, "abre a agenda")
        missing = self.root / "empty"
        missing.mkdir()
        with self.assertRaises(ValueError):
            transcribe_local(ogg, missing)

    def test_launcher_has_backoff_and_limit(self) -> None:
        launcher = write_windows_launcher(self.root, Path("/usr/bin/python3"), Path("/tmp/src"))
        text = launcher.read_text(encoding="utf-8")
        self.assertIn("always-on-stop.flag", text)
        self.assertIn("if %tries% GEQ 8 goto jarvis_giveup", text)
        self.assertIn("set /a wait=wait*2", text)

    def test_scheduled_routine_invalid_after_change(self) -> None:
        routine = {
            "id": "a" * 32,
            "name": "manha",
            "steps": ["status do core", "minhas tarefas"],
            "created_at": "2030-01-01T00:00:00+00:00",
        }

        class Routines:
            def find_routine(self, name):
                return routine

        receipt = execute_scheduled(
            {
                "capability": "command_routines",
                "action": "run",
                "parameters": {
                    "name": "manha",
                    "approved_once": True,
                    "routine_fingerprint": fingerprint(routine),
                },
            },
            routines=Routines(),
            run_routine=lambda item: {"reply": "ok", "action_executed": True},
        )
        self.assertEqual(str(receipt.state), "confirmed")
        routine["steps"] = ["status do core", "minhas notas"]
        changed = execute_scheduled(
            {
                "capability": "command_routines",
                "action": "run",
                "parameters": {
                    "name": "manha",
                    "approved_once": True,
                    "routine_fingerprint": fingerprint(
                        {
                            "id": "a" * 32,
                            "name": "manha",
                            "steps": ["status do core", "minhas tarefas"],
                            "created_at": "2030-01-01T00:00:00+00:00",
                        }
                    ),
                },
            },
            routines=Routines(),
            run_routine=lambda item: {"reply": "não deveria", "action_executed": True},
        )
        self.assertEqual(str(changed.state), "failed")
        self.assertIn("mudou", changed.message)


class AgentTurnApiTests(OfflineCase):
    allow_loopback = True

    def setUp(self):
        super().setUp()
        registry = CapabilityRegistry()
        for name in ("notes", "tasks", "commands"):
            registry.publish(CapabilityStatus(name, CapabilityState.READY))
        self.notes = LocalNoteExecutor(self.root / "notes")
        self.tasks = LocalTaskExecutor(self.root / "tasks")
        store = SQLiteRuntimeStore(self.root / "runtime.sqlite3")
        self.runtime = CoreRuntime(registry, store=store)
        agenda = LocalAgenda(self.root, ProductivityHub(self.root, self.tasks))
        self.commands = ConversationCommands(self.root, registry, self.notes, self.tasks, agenda)
        self.runtime.register_executor("commands", self.commands)
        self.runtime.register_executor("notes", self.notes)
        self.runtime.register_executor("tasks", self.tasks)
        self.autonomy = Autonomy(self.root / "profile")
        self.server = LocalApiServer(
            self.runtime,
            registry,
            notes=self.notes,
            tasks=self.tasks,
            commands=self.commands,
            backups=LocalBackupService(self.root),
            autonomy=self.autonomy,
        )
        self.server.start()
        self.addCleanup(self.server.stop)

    def request(self, path, payload=None, method=None):
        if payload is not None and path == "/v1/turns":
            payload = {"project_id": self.root.name, "time_zone": "UTC", **payload}
        request = Request(
            self.server.url + path,
            data=None if payload is None else json.dumps(payload).encode(),
            headers={
                "Authorization": "Bearer " + self.server.token,
                "Content-Type": "application/json",
            },
            method=method or ("GET" if payload is None else "POST"),
        )
        try:
            with urlopen(request, timeout=8) as response:
                return response.status, json.load(response)
        except HTTPError as error:
            with error:
                return error.code, json.load(error)

    def test_conversa_agent_turn_exposes_steps_fallback_and_pending(self) -> None:
        agent = self.server._agent_mode_service()
        agent.configure({"enabled": True, "provider": "local", "local_model": "fake"})
        calls = {"n": 0}

        def infer(state, messages, tools):
            calls["n"] += 1
            if calls["n"] == 1:
                return {
                    "content": "",
                    "fallback": True,
                    "tool_calls": [{"id": "1", "name": "read_gmail", "arguments": {}}],
                }
            return {
                "content": "",
                "tool_calls": [
                    {"id": "2", "name": "create_note", "arguments": {"content": "nota do agente"}}
                ],
            }

        agent._infer = infer
        status, turn = self.request(
            "/v1/turns", {"text": "leia o correio e anote o ponto principal"}
        )
        self.assertEqual(status, 201, turn)
        self.assertEqual(turn["routing"], "agent")
        self.assertTrue(turn["agent"]["rounds"])
        self.assertEqual(turn["agent"]["rounds"][0]["tool"], "read_gmail")
        self.assertTrue(turn["agent"]["fallback"])
        self.assertTrue(turn["agent"]["pending"])
        pending_id = turn["agent"]["pending"][0]["id"]
        confirm_status, receipt = self.request(
            "/v1/agent-mode/pending", {"action": "confirm", "id": pending_id}
        )
        self.assertEqual(confirm_status, 200, receipt)
        notes = list((self.root / "notes").glob("*.txt"))
        self.assertTrue(notes)
        self.assertIn("nota do agente", notes[0].read_text(encoding="utf-8"))

    def test_computer_tool_names_match_executors(self) -> None:
        opened = self.server._agent_execute("open_app", {"name": "notepad"})
        self.assertTrue(
            opened.get("pending_confirmation") or opened.get("state") or opened.get("error")
        )
        volume = self.server._agent_execute("set_volume", {"level": "40"})
        self.assertNotEqual(volume.get("error"), "Volume deve ser um inteiro de 0 a 100.")
        media = self.server._agent_execute("media_session", {"command": "pausar"})
        self.assertNotEqual(media.get("error"), "Comando de mídia inválido.")
        bad = self.server._agent_execute("open_app", {"name": "powershell"})
        self.assertEqual(bad.get("error"), "Aplicativo fora da lista fechada.")
