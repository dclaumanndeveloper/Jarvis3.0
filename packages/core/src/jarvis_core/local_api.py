"""API HTTP local para adaptadores desktop; nunca exposta fora do loopback."""

from __future__ import annotations

from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, HTTPServer
from datetime import datetime
from dataclasses import dataclass
import ipaddress
import json
import socket
import sys
from pathlib import Path
import zipfile
from secrets import compare_digest, token_urlsafe
from threading import Thread
from typing import Any
from urllib.parse import parse_qs, urlparse

from .api_reviewed import REVIEWED
from .api_reviewed import for_post as reviewed_post
from .api_reviewed import for_status as reviewed_status
from .usage_insights import InsightsError as UsageInsightsError
from .execution_history import HistoryError
from .storage import StorageError
from .capabilities import CapabilityRegistry, CapabilityState, CapabilityStatus
from .notes import LocalNoteExecutor
from .tasks import LocalTaskExecutor
from .backups import LocalBackupService
from .routines import LocalRoutineExecutor
from .runtime import ApprovalRequest, CoreRuntime, RuntimeError
from .turns import ActionProposal
from .memory import LocalMemoryIndex, MemoryEntry, MemoryError
from .memory_graph import build_graph
from .projects import ProjectCatalog, ProjectError
from .project_notebook import ProjectNotebook
from .ollama import OllamaError
from .meetings import Meetings
from .panel_undo import PANEL_CLEARING
from . import external_briefing
from .productivity import ProductivityHub
from .memory_maintenance import MemoryMaintenance
from .workouts import Workouts
import csv
import sqlite3
import time


class LocalApiError(ValueError):
    """A configuração da API local não atende ao limite de segurança."""


@dataclass(frozen=True, slots=True)
class _ContextRequest:
    token: str
    context: str


@dataclass(frozen=True, slots=True)
class _MemoryExclusionRequest:
    token: str
    entry: MemoryEntry


class _LocalHTTPServer(HTTPServer):
    allow_reuse_address = True

    def shutdown_request(self, request):
        # Early rejection (401/413/404) can leave a body in flight. Closing a
        # socket with unread data can reset TCP and discard the HTTP response
        # on Windows. Send FIN first, then drain opaque bytes without parsing
        # or dispatching another request. Both work and total wait are bounded.
        try:
            request.shutdown(socket.SHUT_WR)
            deadline = time.monotonic() + .25
            remaining_bytes = 1024 * 1024
            while remaining_bytes:
                remaining_time = deadline - time.monotonic()
                if remaining_time <= 0:
                    break
                request.settimeout(remaining_time)
                data = request.recv(min(8192, remaining_bytes))
                if not data:
                    break
                remaining_bytes -= len(data)
        except OSError:
            # Includes timeout/reset/disconnected peer; never retry a request.
            pass
        finally:
            self.close_request(request)

    def handle_error(self, request, client_address):
        # Count the failure in the program's own log by exception type only, then keep the
        # standard behaviour (the traceback goes to the sidecar's stderr, as before).
        events = getattr(self, "observability_events", None)
        if events is not None:
            kind = sys.exc_info()[0]
            events.record("error", "api", "unhandled_" + (kind.__name__.casefold() if kind else "exception"))
        super().handle_error(request, client_address)

    def service_actions(self):
        callback = getattr(self, "scheduler_tick", None)
        if callback is not None:
            callback()


class LocalApiServer:
    """Servidor de loopback com token efêmero e processamento serializado.

    A escolha de ``HTTPServer`` (em vez de ThreadingHTTPServer) garante que o
    runtime em memória não seja acessado simultaneamente por requisições da UI.
    UI e core devem preferir IPC quando Tauri estiver disponível; HTTP local é
    um adaptador temporário e autenticado, não uma API remota pública.
    """

    _MAX_BODY_BYTES = 64 * 1024

    def __init__(self, runtime: CoreRuntime, capabilities: CapabilityRegistry, *, notes: LocalNoteExecutor | None = None, tasks: LocalTaskExecutor | None = None, routines: LocalRoutineExecutor | None = None, backups: LocalBackupService | None = None, memory: LocalMemoryIndex | None = None, projects: ProjectCatalog | None = None, local_ai=None, apple_health=None, mcp=None, plans=None, planner=None, semantic=None, agenda=None, vision=None, commands=None, research=None, page_monitors=None, calendars=None, telegram=None, developer=None, plugins=None, geo=None, identity=None, gguf=None, llama_server=None, screen_time=None, ai_providers=None, meetings=None, knowledge=None, browser=None, agents=None, proactive=None, learning=None, face_identity=None, owner_voice=None, gmail_draft=None, window_capture=None, app_update=None, legacy_import=None, documents=None, deep_research=None, fact_extractor=None, user_profile=None, connectors=None, autonomy=None, rate_limits=None, feedback_workspace: Path | None = None, host: str = "127.0.0.1", port: int = 0):
        try:
            address = ipaddress.ip_address(host)
        except ValueError as exc:
            raise LocalApiError("Host da API local deve ser um IP de loopback.") from exc
        if not address.is_loopback:
            raise LocalApiError("API local não pode escutar fora do loopback.")
        if isinstance(port, bool) or not isinstance(port, int) or not 0 <= port <= 65535:
            raise LocalApiError("Porta local inválida.")
        self._runtime = runtime
        self._capabilities = capabilities
        self._notes = notes
        self._knowledge = knowledge
        self._browser = browser
        self._tasks = tasks
        self._backups = backups
        self._routines = routines
        self._memory = memory
        self._projects = projects
        self._local_ai = local_ai
        self._apple_health = apple_health
        self._mcp = mcp
        self._plans = plans
        self._planner = planner
        if planner is not None:
            planner.profiles = self._ai_profile_lookup
            planner.ai_workspace = self._ai_workspace_lookup
        self._semantic = semantic
        if semantic is not None:
            semantic.profiles = self._ai_profile_lookup
        self._agenda = agenda
        self._vision = vision
        if vision is not None:
            vision.profiles = self._ai_profile_lookup
        self._research = research
        if research is not None:
            research.profiles = self._ai_profile_lookup
            research.ai_workspace = self._ai_workspace_lookup
        self._page_monitors = page_monitors
        self._calendars = calendars
        self._telegram = telegram
        self._developer = developer
        if developer is not None:
            developer.profiles = self._ai_profile_lookup
            developer.ai_workspace = self._ai_workspace_lookup
        self._plugins = plugins
        self._geo = geo
        self._identity = identity
        self._face_identity = face_identity
        self._owner_voice = owner_voice
        self._gmail_draft = gmail_draft
        self._app_update = app_update
        self._legacy_import = legacy_import
        self._documents = documents
        self._deep_research = deep_research
        self._fact_extractor = fact_extractor
        self._user_profile = user_profile
        self._connectors = connectors
        self._autonomy = autonomy
        self._rate_limits = rate_limits
        self._feedback_workspace = feedback_workspace
        # Panel approvals the autonomy policy released (level 2 groups): approval id -> decision.
        self._auto_requests: dict[str, tuple] = {}
        self._window_capture = window_capture
        self._gguf = gguf
        self._llama_server = llama_server
        self._screen_time = screen_time
        self._ai_providers = ai_providers
        self._meetings = meetings
        if meetings is not None:
            meetings.profiles = self._ai_profile_lookup
            meetings.ai_workspace = self._ai_workspace_lookup
        self._agents = agents
        if agents is not None:
            agents.profiles = self._ai_profile_lookup
            agents.ai_workspace = self._ai_workspace_lookup
        self._proactive = proactive
        self._learning = learning
        if learning is not None:
            learning.profiles = self._ai_profile_lookup
            learning.ai_workspace = self._ai_workspace_lookup
        self._commands = commands
        self._command_requests = {}
        self._host = host
        self._port = port
        self._token = token_urlsafe(32)
        self._server: _LocalHTTPServer | None = None
        self._thread: Thread | None = None
        self._note_requests: dict[str, ApprovalRequest] = {}
        self._context_requests: dict[str, _ContextRequest] = {}
        self._confirmed_contexts: dict[str, str] = {}
        self._memory_exclusion_requests: dict[str, _MemoryExclusionRequest] = {}
        self._always_on = None
        self._telegram_channel = None
        self._telegram_poller = None
        self._connector_live = None
        self._connector_periodic = None
        self._agent_mode = None
        self._agent_pending = {}
        self._webchat_webhook = None
        self._whatsapp_channel = None
        self._owner_channels: dict[str, Any] = {}
        self._tool_orchestrator = None
        self._react_loop = None
        self._codeact = None
        self._dag_workflows = None
        self._hybrid_agents = None
        self._code_bridge = None
        self._skills_catalog = None
        self._http_sql_tools = None
        self._git_patch_tool = None
        self._media_code_tools = None
        self._weather_fx_tools = None
        self._a11y_browser = None

    @property
    def token(self) -> str:
        """Segredo de sessão para entrega direta ao adaptador desktop; não registre."""
        return self._token

    @property
    def url(self) -> str:
        if self._server is None:
            raise LocalApiError("API local ainda não foi iniciada.")
        host, port = self._server.server_address[:2]
        return f"http://{host}:{port}"

    def _reset_reviewed(self, spec):
        """Drop a reviewed capability's pending reviews and cancel its pending approvals."""
        service = getattr(self, spec.attribute)
        if service:
            service.reset()
            for identifier, request in list(self._note_requests.items()):
                if request.proposal.capability == spec.capability:
                    self._note_requests.pop(identifier)
                    self._runtime.cancel_request(request)

    def _ai_profile_lookup(self, identifier=None):
        """This project's AI profiles for Developer Mode; read on demand, never cached."""
        if self._ai_providers is None:
            return [] if identifier is None else None
        profiles = self._ai_providers.snapshot()["profiles"]
        if identifier is None:
            return [dict(item) for item in profiles]
        return next((dict(item) for item in profiles if item["id"] == identifier), None)

    def _ai_workspace_lookup(self):
        """Active project workspace for project-scoped AI keyring lookup; read on demand."""
        if self._ai_providers is None:
            return None
        return getattr(self._ai_providers, "workspace", None)

    def _feedback_dir(self):
        if self._feedback_workspace is not None:
            return self._feedback_workspace
        if self._backups is not None:
            return self._backups.data_dir
        if self._projects is not None:
            return self._projects.workspace(self._projects.active().id)
        return None

    def _meetings_service(self):
        if self._meetings is not None:
            return self._meetings
        if self._backups is None:
            return None
        return Meetings(
            self._backups.data_dir / "meetings",
            self._local_ai,
            profiles=self._ai_profile_lookup,
            ai_workspace=self._ai_workspace_lookup,
        )

    def _scheduler_service(self):
        if self._backups is None:
            return None
        from .scheduler import GenericScheduler
        return GenericScheduler(self._backups.data_dir, autonomy=self._autonomy)

    def _morning_briefing_service(self):
        if self._backups is None:
            return None
        from .morning_briefing import MorningBriefingService
        return MorningBriefingService(
            self._backups.data_dir,
            connectors=self._connectors,
            agenda=self._agenda,
            calendars=self._calendars,
        )

    def _always_on_service(self):
        if self._backups is None:
            return None
        if self._always_on is None:
            from .always_on_service import AlwaysOnService, default_service_runner
            import sys

            source = Path(__file__).resolve().parents[1]
            data_dir = getattr(self, "_profile_data_dir", None) or self._backups.data_dir
            self._always_on = AlwaysOnService(
                data_dir,
                autonomy=self._autonomy,
                service_runner=default_service_runner(
                    data_dir, Path(sys.executable), source
                ),
            )
        return self._always_on

    def _tick_generic_scheduler(self) -> None:
        service = self._scheduler_service()
        if service is None:
            return
        from .receipts import EffectState
        from .scheduler_runtime import execute_scheduled

        def executor(task):
            receipt = execute_scheduled(
                task,
                notes=self._notes,
                tasks=self._tasks,
                briefing=self._morning_briefing_service(),
                routines=getattr(self._commands, "routines", None) if self._commands is not None else None,
                run_routine=self._run_scheduled_routine,
            )
            if receipt.state is EffectState.FAILED and receipt.evidence.get("execution_skipped"):
                raise RuntimeError(receipt.message)
            self._runtime.record_scheduled_effect(
                f"Agendador: {task.get('name', 'tarefa')}", receipt
            )
            if (
                task.get("capability") == "morning_briefing"
                and receipt.state is EffectState.CONFIRMED
            ):
                self._deliver_briefing_telegram(receipt)
            if receipt.state is EffectState.UNCERTAIN:
                raise RuntimeError(receipt.message)
            return receipt

        try:
            service.run_due(executor=executor)
        except (OSError, ValueError, RuntimeError, TypeError, KeyError):
            pass

    def _heartbeat_always_on(self) -> None:
        service = self._always_on_service()
        if service is None:
            return
        now = time.monotonic()
        last = getattr(self, "_always_on_beat", 0.0)
        if now - last < 30:
            return
        self._always_on_beat = now
        try:
            if service.status().get("enabled"):
                service.heartbeat()
        except (OSError, ValueError):
            pass

    def _telegram_channel_service(self):
        if self._backups is None:
            return None
        if self._telegram_channel is None:
            from .telegram_channel import TelegramConversationChannel
            self._telegram_channel = TelegramConversationChannel(
                self._backups.data_dir,
                autonomy=self._autonomy,
                responder=getattr(self._runtime, "_responder", None),
                send_fn=self._telegram_send_reply,
            )
        return self._telegram_channel

    def _telegram_send_reply(self, chat_id, text):
        if self._telegram is None:
            return
        try:
            self._telegram._worker({
                "workspace": self._telegram.workspace,
                "action": "send_reply",
                "chat_id": str(chat_id),
                "text": str(text)[:4096],
            })
        except Exception as exc:
            channel = self._telegram_channel
            if channel is not None:
                channel.record_error("resposta Telegram: " + str(exc)[:160])
            raise

    def _deliver_briefing_telegram(self, receipt) -> None:
        briefing = self._morning_briefing_service()
        channel = self._telegram_channel_service()
        if briefing is None or channel is None:
            return
        status = channel.status()
        if not status.get("paired"):
            return
        latest = briefing.latest()
        text = str((latest or {}).get("text") or "").strip()
        if not text:
            return
        owner = None
        try:
            state_owner = channel._read().get("owner_chat_id")
            owner = state_owner
        except Exception:
            return
        if not owner:
            return
        try:
            self._telegram_send_reply(owner, text[:4096])
        except Exception as exc:
            channel.record_error("briefing Telegram: " + str(exc)[:160])

    def _telegram_poller_service(self):
        channel = self._telegram_channel_service()
        if channel is None or self._telegram is None:
            return None
        if self._telegram_poller is None:
            from .telegram_poll import TelegramConversationPoller
            self._telegram_poller = TelegramConversationPoller(
                channel, self._telegram._worker, self._telegram.workspace
            )
            self._telegram_poller.start()
        return self._telegram_poller

    def _connector_live_service(self):
        if self._connectors is None or self._backups is None:
            return None
        if self._connector_live is None:
            from .connector_live import ConnectorLiveService
            workspace = Path(self._connectors.workspace)
            self._connector_live = ConnectorLiveService(workspace, self._connectors)
        return self._connector_live

    def _connector_periodic_service(self):
        if self._connectors is None or self._backups is None:
            return None
        if getattr(self, "_connector_periodic", None) is None:
            from .connector_periodic import ConnectorPeriodicService
            workspace = Path(self._connectors.workspace)
            self._connector_periodic = ConnectorPeriodicService(workspace, self._connectors)
        return self._connector_periodic

    def _run_scheduled_routine(self, routine):
        commands = self._commands
        if commands is None or commands.routines is None:
            return {"reply": "Rotinas indisponíveis.", "action_executed": False}
        name = routine.get("name")
        started = commands.routines._run_start(name)
        approved = commands.routines._approve_plan()
        if not isinstance(approved, dict) or not approved.get("approved_plan"):
            return {"reply": str(started), "action_executed": False}
        from .local_zone import local_zone_name
        return self._execute_approved_plan(local_zone_name(), "user", max_level=1)

    def _notify_pending_telegram(self):
        channel = self._telegram_channel
        if channel is None or self._autonomy is None:
            return
        decision = self._autonomy.decide("telegram", "apply", "send_text", origin="user")
        if not decision.auto:
            return
        pending = []
        try:
            pending.extend(channel.status().get("pending_proposals") or [])
        except Exception:
            return
        scheduler = self._scheduler_service()
        if scheduler is not None:
            pending.extend(scheduler.snapshot().get("proposals") or [])
        seen = getattr(self, "_pending_notified", set())
        fresh = [item for item in pending if isinstance(item, dict) and item.get("id") not in seen]
        if not fresh:
            return
        owner = None
        try:
            owner = channel._read().get("owner_chat_id")
        except Exception:
            return
        if not owner:
            return
        try:
            self._telegram_send_reply(
                owner,
                f"{len(fresh)} ação(ões) esperam confirmação no aplicativo Jarvis.",
            )
            for item in fresh:
                seen.add(item.get("id"))
            self._pending_notified = seen
        except Exception as exc:
            channel.record_error("aviso de pendência: " + str(exc)[:160])

    def _agent_mode_service(self):
        if self._backups is None:
            return None
        if self._agent_mode is None:
            from .agent_mode import AgentMode
            consent = getattr(self._ai_providers, "consent", None) if self._ai_providers else None
            data_dir = getattr(self, "_profile_data_dir", None) or self._backups.data_dir
            self._agent_mode = AgentMode(
                Path(data_dir),
                autonomy=self._autonomy,
                consent=consent,
                infer=self._agent_infer,
                execute=self._agent_execute,
            )
        return self._agent_mode

    def _agent_infer(self, state, messages, tools):
        provider = state.get("provider") or "nvidia"
        if provider == "nvidia":
            if self._ai_providers is None:
                raise ValueError("Perfis de IA indisponíveis.")
            consent = getattr(self._ai_providers, "consent", None)
            if consent is None or not consent.allowed("tools"):
                raise ValueError("Consentimento de ferramentas NVIDIA desligado.")
            profiles = self._ai_providers.snapshot().get("profiles") or []
            selected = next((p for p in profiles if p.get("provider") == "nvidia"), None)
            if selected is None:
                raise ValueError("Cadastre um perfil NVIDIA para o modo agente.")
            from .nvidia_cloud import chat_with_tools, profile_key
            key = profile_key(self._ai_providers.workspace, selected)
            try:
                return chat_with_tools(
                    key, messages, tools, model=state.get("model") or selected.get("model")
                )
            except Exception:
                if state.get("fallback_local") and state.get("local_model"):
                    local = self._agent_mode._call_local(state, messages, tools)
                    local["fallback"] = True
                    return local
                raise
        return self._agent_mode._call_local(state, messages, tools)

    def _agent_execute(self, name, arguments, *, owner_confirmed=False):
        args = arguments if isinstance(arguments, dict) else {}
        if name == "list_tasks":
            return self._orchestrator_executor("list_tasks", args)
        if name == "search_memory":
            return self._orchestrator_executor("search_memory", args)
        if name == "list_notes":
            items = []
            if self._notes is not None and hasattr(self._notes, "list"):
                items = [
                    {"id": item.get("id"), "title": str(item.get("preview") or "")[:80]}
                    for item in self._notes.list()[:50]
                ]
            return {"notes": items}
        if name == "agenda_today":
            items = []
            if self._agenda is not None:
                items = self._agenda.snapshot().get("items", [])[:30]
            calendars = self._calendars.briefing_sources() if self._calendars is not None else {}
            return {"agenda": items, "calendars": calendars, "untrusted_content": bool(calendars)}
        if name == "core_status":
            autonomy = self._autonomy.snapshot() if self._autonomy is not None and hasattr(self._autonomy, "snapshot") else {}
            return {"core": "ready", "autonomy": autonomy}
        if name == "create_note":
            return self._orchestrator_executor("create_note", args)
        if name == "create_task" and self._tasks is not None:
            from .turns import ActionProposal as Proposal
            receipt = self._tasks(Proposal("tasks", "create", {"title": str(args.get("title") or "")[:500]}, "Tarefa do agente"))
            return {"state": str(receipt.state), "message": receipt.message}
        if name == "update_task" and self._tasks is not None:
            from .turns import ActionProposal as Proposal
            task_id = str(args.get("id") or args.get("task_id") or "")
            current = next((item for item in self._tasks.list() if item.get("id") == task_id), None)
            due = None if current is None else (current.get("due_date") or None)
            receipt = self._tasks(
                Proposal(
                    "tasks",
                    "update",
                    {
                        "task_id": task_id,
                        "title": str(args.get("title") or "")[:500],
                        "due_date": due,
                    },
                    "Tarefa atualizada pelo agente",
                )
            )
            return {"state": str(receipt.state), "message": receipt.message}
        if name == "generate_briefing":
            service = self._morning_briefing_service()
            if service is None:
                raise ValueError("Briefing indisponível.")
            entry = service.generate()
            return {"id": entry.get("id"), "text": entry.get("text")}
        if name in {"read_gmail", "read_drive", "read_notion"}:
            kind = {"read_gmail": "gmail", "read_drive": "google_drive", "read_notion": "notion"}[name]
            items = []
            if self._connectors is not None:
                for connector in self._connectors.status().get("connectors", []):
                    if connector.get("kind") == kind:
                        items.extend(self._connectors.list_items(connector["id"], limit=8))
            return {
                "items": [
                    {"title": i.get("title"), "untrusted_content": True} for i in items[:20]
                ],
                "untrusted_content": True,
            }
        if name == "read_calendar":
            sources = self._calendars.briefing_sources() if self._calendars is not None else {}
            return {"calendars": sources, "untrusted_content": True}
        if name == "open_app":
            from .desktop import APPS
            raw = str(args.get("name") or args.get("app") or "").strip().casefold()
            aliases = {
                "notepad": "bloco de notas",
                "bloco de notas": "bloco de notas",
                "calc": "calculadora",
                "calculadora": "calculadora",
                "explorer": "explorador de arquivos",
                "arquivos": "arquivos",
                "explorador de arquivos": "explorador de arquivos",
                "camera": "camera",
                "câmera": "câmera",
                "settings": "configurações",
                "configuracoes": "configuracoes",
                "configurações": "configurações",
                "chrome": "chrome",
                "edge": "edge",
            }
            app = aliases.get(raw, raw)
            if app not in APPS:
                return {"pending_confirmation": False, "error": "Aplicativo fora da lista fechada."}
            return self._agent_computer(
                "desktop", "open_app", {"app": app}, owner_confirmed=owner_confirmed
            )
        if name == "set_volume":
            level = args.get("level")
            if isinstance(level, str) and level.strip().isdigit():
                level = int(level.strip())
            if type(level) is not int or not 0 <= level <= 100:
                return {"error": "Volume deve ser um inteiro de 0 a 100."}
            return self._agent_computer(
                "media", "set_volume", {"level": level}, owner_confirmed=owner_confirmed
            )
        if name == "media_session":
            raw_command = str(args.get("command") or "").strip().casefold()
            command = {
                "pause": "pause",
                "pausar": "pause",
                "play": "play",
                "tocar": "play",
                "retomar": "play",
                "next": "next",
                "proxima": "next",
                "próxima": "next",
                "previous": "previous",
                "anterior": "previous",
            }.get(raw_command, "")
            if not command:
                return {"error": "Comando de mídia inválido."}
            app_id = str(args.get("app_id") or "")
            media = self._runtime._executors.get("media")
            if not app_id and media is not None:
                try:
                    listing = media.sessions()
                    sessions = listing.get("sessions") if isinstance(listing, dict) else listing
                    if sessions:
                        app_id = str(sessions[0].get("app_id") or "")
                except (ValueError, OSError, RuntimeError):
                    app_id = ""
            return self._agent_computer(
                "media",
                "session",
                {"command": command, "app_id": app_id},
                owner_confirmed=owner_confirmed,
            )
        if name == "pilot_session":
            pilot = self._pilot_service()
            return pilot.propose(str(args.get("goal") or ""))
        raise ValueError("Ferramenta sem executor.")

    def _agent_computer(self, capability, action, parameters, *, owner_confirmed=False):
        if self._autonomy is None:
            raise ValueError("Autonomia indisponível.")
        decision = self._autonomy.decide(capability, action, None, origin="user")
        if not owner_confirmed and (not decision.auto or decision.level != 2):
            return {"pending_confirmation": True, "reason": decision.reason}
        executor = self._runtime._executors.get(capability)
        if executor is None:
            if owner_confirmed:
                return {"error": "executor_unavailable"}
            return {"pending_confirmation": True, "reason": "executor_unavailable"}
        from .turns import ActionProposal as Proposal
        receipt = executor(Proposal(capability, action, parameters, f"Agente: {capability}.{action}"))
        self._autonomy.record(decision, capability, action, str(receipt.state), receipt.message)
        return {"state": str(receipt.state), "message": receipt.message}

    def _pilot_service(self):
        if getattr(self, "_pilot", None) is None:
            from .pilot import PilotService
            data_dir = getattr(self, "_profile_data_dir", None) or (
                self._backups.data_dir if self._backups is not None else Path(".")
            )
            self._pilot = PilotService(
                Path(data_dir),
                autonomy=self._autonomy,
                planner=self._pilot_plan,
            )
        return self._pilot

    def _pilot_plan(self, goal, tree, history):
        from .pilot import PilotError, plan_from_model

        agent = self._agent_mode_service()
        if agent is None or not agent.status().get("enabled"):
            raise PilotError("Ligue o modo agente para o Pilot seguir o objetivo.")
        state = agent.status()
        return plan_from_model(self._agent_infer, state, goal, tree, history)

    def _store_agent_pending(self, ran):
        stored = []
        now = time.monotonic()
        for item in ran.get("pending") or []:
            if not isinstance(item, dict):
                continue
            identifier = token_urlsafe(12)
            self._agent_pending[identifier] = {
                "tool": item.get("tool"),
                "arguments": item.get("arguments") if isinstance(item.get("arguments"), dict) else {},
                "reason": item.get("reason"),
                "expires": now + 300,
            }
            stored.append(
                {
                    "id": identifier,
                    "approval_id": identifier,
                    "tool": item.get("tool"),
                    "capability": item.get("tool"),
                    "action": "confirm",
                    "reason": item.get("reason"),
                    "message": "Confirme esta ação do modo agente.",
                }
            )
        return stored

    def _confirm_agent_pending(self, identifier):
        item = self._agent_pending.pop(str(identifier or ""), None)
        if item is None or item["expires"] < time.monotonic():
            raise ValueError("Pendência do modo agente expirada. Peça de novo.")
        result = self._agent_execute(
            str(item.get("tool") or ""),
            item.get("arguments") or {},
            owner_confirmed=True,
        )
        if isinstance(result, dict) and result.get("pending_confirmation"):
            raise ValueError("A ação ainda pede outra confirmação.")
        return result

    def _owner_text_result(self, text, zone, origin="user", *, max_level=2):
        """Processa um comando da Conversa e devolve o resultado sem HTTP."""
        if self._commands is None or not isinstance(text, str) or not text.strip():
            result = self._runtime.process_turn(text if isinstance(text, str) else "")
            return {"reply": result.response.content, "action_executed": False, "proposal": None}
        if not self._commands.recognizes(text):
            result = self._runtime.process_turn(text)
            return {"reply": result.response.content, "action_executed": False, "proposal": None}
        outcome = self._commands.prepare(text, zone)
        if outcome.get("routing") == "approved_plan":
            return self._execute_approved_plan(zone, origin, max_level=max_level)
        review = outcome.get("review")
        if not review:
            result = self._runtime.process_local_reply(text, outcome["message"])
            return {"reply": result.response.content, "action_executed": False, "proposal": None}
        parameters = {"request_id": review["request_id"], "payload_hash": review["payload_hash"]}
        turn = self._runtime.receive("Ação local revisada na conversa")
        request = self._runtime.request_approval(
            turn.id, ActionProposal("commands", "apply", parameters, self._commands.summary(parameters))
        )
        decision = self._autonomy_decision(review, origin)
        if decision is not None and decision.auto and decision.level <= max_level:
            receipt = self._runtime.confirm_and_execute(
                request, autonomy={"autonomy_level": decision.level, "autonomy_group": decision.group}
            )
            self._commands.discard(parameters)
            self._autonomy.record(decision, review["capability"], review["action"], str(receipt.state), receipt.message)
            state = str(receipt.state)
            return {
                "reply": receipt.message,
                "action_executed": state == "confirmed",
                "proposal": None,
                "receipt_state": state,
                "needs_app_confirmation": False,
                "stop": state in {"failed", "uncertain"},
            }
        self._note_requests[request.approval_id] = request
        self._command_requests[request.approval_id] = {
            "request": request, "turn_id": turn.id, "expires": time.monotonic() + 300
        }
        result = self._runtime.process_local_reply(
            text, "Confirme esta ação no aplicativo. Nada foi executado pelo canal."
        )
        return {
            "reply": result.response.content,
            "action_executed": False,
            "proposal": {"approval_id": request.approval_id},
            "needs_app_confirmation": True,
            "stop": True,
        }

    def _execute_approved_plan(self, zone, origin, *, max_level=1):
        commands = self._commands
        run = commands.current_run() if commands is not None else None
        if run is None or not run.get("approved"):
            return {
                "reply": "Nenhum plano aprovado em andamento.",
                "action_executed": False,
                "proposal": None,
            }
        lines = [f"Plano da rotina “{run['name']}” aprovado."]
        executed = False
        pending = None
        while True:
            run = commands.current_run()
            if run is None:
                break
            index, total = run["index"], len(run["steps"])
            if index >= total:
                commands.stop_run()
                break
            step = run["steps"][index]
            result = self._owner_text_result(step, zone, origin, max_level=max_level)
            commands.advance_run()
            lines.append(f"Passo {index + 1} de {total}: {result.get('reply') or ''}")
            executed = executed or bool(result.get("action_executed"))
            if result.get("needs_app_confirmation") or result.get("stop"):
                pending = result.get("proposal")
                if result.get("needs_app_confirmation"):
                    lines.append("A rotina parou: confirme o passo de risco no aplicativo.")
                else:
                    lines.append("A rotina parou por falha ou resultado incerto.")
                    commands.stop_run()
                break
        return {
            "reply": "\n".join(lines)[:4000],
            "action_executed": executed,
            "proposal": pending,
            "needs_app_confirmation": pending is not None,
        }

    def _drain_telegram_channel(self):
        poller = self._telegram_poller
        channel = self._telegram_channel
        if poller is None or channel is None:
            if channel is not None and channel.status().get("polling"):
                self._telegram_poller_service()
            return
        from .local_zone import local_zone_name

        zone = None
        try:
            stored = (channel.status() or {}).get("time_zone") or ""
            zone = stored or local_zone_name()
        except Exception as exc:
            channel.record_error("fuso: " + str(exc)[:120])
            zone = "UTC"
        drained = poller.drain()
        handled_ok = True
        for update in drained:
            if update.get("is_bot"):
                continue
            if not str(update.get("text") or "").strip() and not update.get("voice_file_id"):
                continue
            if not str(update.get("text") or "").strip() and update.get("voice_file_id"):
                try:
                    saved = self._telegram._worker({
                        "workspace": self._telegram.workspace,
                        "action": "download_voice",
                        "file_id": str(update.get("voice_file_id")),
                    })
                    from .telegram_voice import transcribe_local
                    update = dict(update)
                    data_dir = getattr(self, "_profile_data_dir", None) or (
                        self._backups.data_dir if self._backups is not None else None
                    )
                    update["text"] = transcribe_local(Path(saved["path"]), data_dir)
                except Exception as exc:
                    handled_ok = False
                    channel.record_error("voz: " + str(exc)[:160])
                    try:
                        owner = channel.status()
                        if owner.get("paired"):
                            self._telegram_send_reply(
                                channel._read().get("owner_chat_id"),
                                "Não transcrevi a nota de voz no aparelho. Envie o pedido em texto.",
                            )
                    except Exception:
                        pass
                    continue
            try:
                def _telegram_command(text, _zone=zone):
                    agent = self._agent_mode_service()
                    if agent is not None and agent.status().get("enabled"):
                        ran = agent.run(text, origin="user", channel="telegram")
                        return {
                            "reply": ran["reply"],
                            "action_executed": any(
                                step.get("write") and not step.get("pending")
                                for step in ran.get("rounds") or []
                            ),
                            "proposal": (self._store_agent_pending(ran) or [None])[0],
                            "needs_app_confirmation": bool(ran.get("pending")),
                        }
                    return self._owner_text_result(text, _zone, "user", max_level=1)

                channel.handle_inbound(update, command_handler=_telegram_command)
            except Exception as exc:
                handled_ok = False
                channel.record_error("tratar mensagem: " + str(exc)[:160])
        if handled_ok:
            try:
                poller.commit_offset()
                channel.clear_error()
            except Exception as exc:
                channel.record_error("offset: " + str(exc)[:160])
        if poller.last_error:
            channel.record_error(poller.last_error)

    def _orchestrator_executor(self, tool_name, arguments):
        args = arguments if isinstance(arguments, dict) else {}
        if tool_name == "list_tasks":
            items = []
            if self._tasks is not None:
                items = [
                    {"id": item.get("id"), "title": item.get("title"), "status": item.get("status")}
                    for item in self._tasks.list()[:50]
                ]
            return {"tasks": items, "count": len(items)}
        if tool_name == "search_memory":
            query = str(args.get("query") or args.get("q") or "")[:200]
            hits = self._memory.search(query) if self._memory is not None and query else ()
            return {"hits": [{"id": h.id, "title": h.title} for h in list(hits)[:20]]}
        if tool_name == "create_note":
            if self._notes is None:
                raise ValueError("Notas indisponíveis.")
            content = str(args.get("content") or args.get("text") or "").strip()
            if not content:
                raise ValueError("Nota sem texto.")
            from .turns import ActionProposal as Proposal
            receipt = self._notes(
                Proposal("notes", "create", {"content": content[:10_000]}, "Nota do orquestrador")
            )
            return {"state": str(receipt.state), "message": receipt.message}
        if tool_name == "summarize_feeds":
            items = []
            if self._connectors is not None:
                for connector in self._connectors.status().get("connectors", []):
                    if connector.get("kind") in {"gmail", "feeds", "notion", "google_drive"}:
                        items.extend(self._connectors.list_items(connector["id"], limit=5))
            return {
                "items": [
                    {"title": i.get("title"), "untrusted_content": True} for i in items[:20]
                ]
            }
        raise ValueError("Ferramenta sem executor real.")

    def _webchat_webhook_service(self):
        if self._backups is None:
            return None
        if self._webchat_webhook is None:
            from .webchat_webhook import WebchatWebhookService
            self._webchat_webhook = WebchatWebhookService(
                self._backups.data_dir,
                host=self._host,
                responder=getattr(self._runtime, "_responder", None),
            )
        return self._webchat_webhook

    def _channel_sessions_service(self):
        if self._backups is None:
            return None
        from .channel_sessions import ChannelSessionStore
        return ChannelSessionStore(self._backups.data_dir)

    def _whatsapp_channel_service(self):
        if self._backups is None:
            return None
        if self._whatsapp_channel is None:
            from .whatsapp_channel import WhatsAppChannel
            self._whatsapp_channel = WhatsAppChannel(
                self._backups.data_dir,
                autonomy=self._autonomy,
                responder=getattr(self._runtime, "_responder", None),
            )
        return self._whatsapp_channel

    def _owner_channel_service(self, name: str):
        if self._backups is None:
            return None
        if name in self._owner_channels:
            return self._owner_channels[name]
        responder = getattr(self._runtime, "_responder", None)
        factory = None
        if name == "discord":
            from .discord_channel import DiscordChannel
            factory = DiscordChannel
        elif name == "slack":
            from .slack_channel import SlackChannel
            factory = SlackChannel
        elif name == "signal":
            from .signal_channel import SignalChannel
            factory = SignalChannel
        elif name == "matrix":
            from .matrix_channel import MatrixChannel
            factory = MatrixChannel
        elif name == "teams":
            from .teams_channel import TeamsChannel
            factory = TeamsChannel
        if factory is None:
            return None
        svc = factory(self._backups.data_dir, autonomy=self._autonomy, responder=responder)
        self._owner_channels[name] = svc
        return svc

    def _tool_orchestrator_service(self):
        if self._backups is None:
            return None
        if self._tool_orchestrator is None:
            from .tool_orchestrator import ToolOrchestrator
            self._tool_orchestrator = ToolOrchestrator(self._backups.data_dir, autonomy=self._autonomy)
        return self._tool_orchestrator

    def _react_service(self):
        if self._react_loop is None:
            from .react_codeact import ReactLoop
            self._react_loop = ReactLoop()
        return self._react_loop

    def _codeact_service(self):
        if self._backups is None:
            return None
        if self._codeact is None:
            from .react_codeact import CodeActSandbox
            self._codeact = CodeActSandbox(self._backups.data_dir)
        return self._codeact

    def _dag_workflow_service(self):
        if self._backups is None:
            return None
        if self._dag_workflows is None:
            from .dag_workflows import DagWorkflowEngine
            self._dag_workflows = DagWorkflowEngine(self._backups.data_dir)
        return self._dag_workflows

    def _hybrid_agents_service(self):
        if self._hybrid_agents is None:
            from .hybrid_agents import HybridAgentOrchestrator
            self._hybrid_agents = HybridAgentOrchestrator()
        return self._hybrid_agents

    def _code_bridge_service(self):
        if self._backups is None:
            return None
        if self._code_bridge is None:
            from .code_agent_bridge import CodeAgentBridge
            self._code_bridge = CodeAgentBridge(self._backups.data_dir)
        return self._code_bridge

    def _skills_catalog_service(self):
        if self._backups is None:
            return None
        if self._skills_catalog is None:
            from .skills_catalog import SkillsCatalogService
            self._skills_catalog = SkillsCatalogService(self._backups.data_dir)
        return self._skills_catalog

    def _http_sql_tools_service(self):
        if self._http_sql_tools is None:
            from .http_sql_tools import HttpSqlToolService
            self._http_sql_tools = HttpSqlToolService()
        return self._http_sql_tools

    def _git_patch_tool_service(self):
        if self._git_patch_tool is None:
            from .git_patch_tool import GitPatchToolService
            self._git_patch_tool = GitPatchToolService()
        return self._git_patch_tool

    def _media_code_tools_service(self):
        if self._backups is None:
            return None
        if self._media_code_tools is None:
            from .media_code_tools import MediaCodeToolsService
            self._media_code_tools = MediaCodeToolsService(self._backups.data_dir)
        return self._media_code_tools

    def _weather_fx_tools_service(self):
        if self._weather_fx_tools is None:
            from .weather_fx_tools import WeatherFxToolsService
            self._weather_fx_tools = WeatherFxToolsService()
        return self._weather_fx_tools

    def _a11y_browser_service(self):
        if self._a11y_browser is None:
            from .a11y_browser import A11yBrowserService
            self._a11y_browser = A11yBrowserService()
        return self._a11y_browser

    def start(self) -> None:
        if self._server is not None:
            raise LocalApiError("API local já está iniciada.")
        server = _LocalHTTPServer((self._host, self._port), self._handler())
        observability = getattr(self._runtime, "observability", None)
        server.observability_events = None if observability is None else observability.events
        def tick():
            self._expire_commands()
            self._expire_ai_reviews()
            if self._ai_providers is not None:
                self._ai_providers.drain_audit(self._runtime.record_scheduled_effect)
            if self._calendars is not None:
                try:
                    self._calendars.tick_background()  # phase 15.5: only if armed by a confirmed opt-in
                    self._calendars.drain_audit(self._runtime.record_scheduled_effect)
                except (OSError, ValueError, RuntimeError, sqlite3.Error): pass
            if self._telegram is not None:
                try:
                    self._telegram.auto.tick()
                    self._telegram.drain_audit(self._runtime.record_scheduled_effect)
                except (OSError, ValueError, RuntimeError, sqlite3.Error): pass
            if self._page_monitors is not None:
                self._page_monitors.schedules.tick()
                try: self._page_monitors.drain_audit(self._runtime.record_scheduled_effect)
                except (OSError, ValueError, RuntimeError, sqlite3.Error): pass
            if self._research is not None:
                self._research.publish()
                try: self._research.drain_audit(self._runtime.record_scheduled_effect)
                except (OSError, ValueError, RuntimeError, sqlite3.Error): pass
            if self._gguf is not None:
                self._gguf.drain_audit(self._runtime.record_scheduled_effect)
            if self._llama_server is not None:
                self._llama_server.drain_audit(self._runtime.record_scheduled_effect)
            if self._screen_time is not None:
                self._screen_time.drain_audit(self._runtime.record_scheduled_effect)
            if self._vision is not None:
                self._vision.publish()
                self._vision.drain_audit(self._runtime.record_scheduled_effect)
            if self._agenda is not None:
                for summary, receipt in self._agenda.tick():
                    self._runtime.record_scheduled_effect(summary, receipt)
                self._capabilities.publish(CapabilityStatus("agenda", CapabilityState.DEGRADED if self._agenda.paused else CapabilityState.READY, "Lembretes na caixa local enquanto este projeto estiver aberto; revisão obrigatória."))
            if self._routines is not None and self._tasks is not None:
                try:
                    self._routines.tick(self._tasks, audit=self._runtime.record_scheduled_effect)
                except (OSError, ValueError, TypeError, KeyError):
                    pass  # Keep core available; malformed schedules never authorize more work.
            if self._apple_health is not None:
                try: self._apple_health.drain_audit(self._runtime.record_scheduled_effect)
                except (OSError, ValueError, RuntimeError): pass
            if self._mcp is not None:
                try: self._mcp.drain_audit(self._runtime.record_scheduled_effect)
                except (OSError, ValueError, RuntimeError): pass
            if self._planner is not None:
                try: self._planner.drain_audit(self._runtime.record_scheduled_effect)
                except (OSError, ValueError, RuntimeError): pass
            if self._semantic is not None:
                try: self._semantic.drain_audit(self._runtime.record_scheduled_effect)
                except (OSError, ValueError, RuntimeError): pass
            self._tick_generic_scheduler()
            try:
                self._notify_pending_telegram()
            except (OSError, ValueError, RuntimeError):
                pass
            self._heartbeat_always_on()
            try:
                self._drain_telegram_channel()
            except (OSError, ValueError, RuntimeError):
                pass
            live = self._connector_live
            if live is not None:
                try:
                    live.tick()
                except (OSError, ValueError, RuntimeError):
                    pass
            extra = self._connector_periodic_service()
            if extra is not None:
                try:
                    extra.tick()
                except (OSError, ValueError, RuntimeError):
                    pass
        server.scheduler_tick = tick
        self._server = server
        self._thread = Thread(
            target=lambda: server.serve_forever(poll_interval=2.0),
            name="jarvis-local-api",
            daemon=True,
        )
        self._thread.start()
        try:
            channel = self._telegram_channel_service()
            if channel is not None and channel.status().get("polling"):
                self._telegram_poller_service()
        except (OSError, ValueError):
            pass

    def stop(self) -> None:
        if self._server is None:
            return
        server, thread = self._server, self._thread
        self._server, self._thread = None, None
        server.shutdown()
        server.server_close()
        if thread is not None:
            thread.join(timeout=2)
        if self._apple_health is not None:
            self._apple_health.close()
            self._apple_health.drain_audit(self._runtime.record_scheduled_effect)
        if self._mcp is not None:
            self._mcp.close()
            self._mcp.drain_audit(self._runtime.record_scheduled_effect)
        if self._planner is not None:
            self._planner.close()
            self._planner.drain_audit(self._runtime.record_scheduled_effect)
        if self._semantic is not None:
            self._semantic.close()
            self._semantic.drain_audit(self._runtime.record_scheduled_effect)
        if self._vision is not None:
            self._vision.close()
            self._vision.drain_audit(self._runtime.record_scheduled_effect)
        if self._commands is not None:
            self._commands.discard_all()
        if self._ai_providers is not None:
            self._ai_providers.close()
            self._ai_providers.drain_audit(self._runtime.record_scheduled_effect)
            self._expire_ai_reviews()
        if self._research is not None:
            self._research.close()
            self._research.drain_audit(self._runtime.record_scheduled_effect)
        if self._page_monitors is not None:
            self._page_monitors.close()
            self._page_monitors.drain_audit(self._runtime.record_scheduled_effect)
        if self._gmail_draft is not None:
            self._gmail_draft.close()
        if self._calendars is not None:
            self._calendars.close()
            self._calendars.drain_audit(self._runtime.record_scheduled_effect)
        if self._developer is not None:
            self._developer.close()
        if self._plugins is not None:
            self._plugins.close()
        if self._geo is not None:
            self._geo.close()
        if self._identity is not None:
            self._identity.close()
        if self._gguf is not None:
            self._gguf.close()
        if self._llama_server is not None:
            self._llama_server.close()
        if self._screen_time is not None:
            self._screen_time.close()
        if self._agents is not None:
            self._agents.close()
        if self._proactive is not None:
            self._proactive.close()
        if self._learning is not None:
            self._learning.close()
        if self._telegram is not None:
            self._telegram.close()
            try: self._telegram.drain_audit(self._runtime.record_scheduled_effect)
            except (OSError, ValueError, RuntimeError, sqlite3.Error): pass
        if self._telegram_poller is not None:
            self._telegram_poller.close()
            self._telegram_poller = None

    def _autonomy_decision(self, review, origin="user"):
        """What the autonomy policy says about a Conversa review; ``external`` always asks."""
        if self._autonomy is None:
            return None
        data = review.get("data") if isinstance(review.get("data"), dict) else {}
        sub = data.get("operation") if review.get("capability") == "agenda" else None
        return self._autonomy.decide(
            review["capability"], review["action"], sub if isinstance(sub, str) else None,
            origin=origin, undo=review.get("undo") is True,
        )

    def _panel_autonomy(self, request, service):
        """Telegram and external calendars panels: the level 2 groups may skip the click."""
        if self._autonomy is None:
            return None
        try:
            sub = service.review_action(request.proposal.parameters)
        except (ValueError, KeyError, TypeError):
            return None
        decision = self._autonomy.decide(request.proposal.capability, request.proposal.action, sub if isinstance(sub, str) else None, origin="user")
        if decision.auto:
            self._auto_requests = {key: value for key, value in self._auto_requests.items() if key in self._note_requests}
            self._auto_requests[request.approval_id] = (decision, sub)
        return decision.public()

    def _autonomous_command(self, request, review, decision, result, routing):
        """Run a review the policy allowed, through the same runtime, receipt and audit."""
        mark = {"autonomy_level": decision.level, "autonomy_group": decision.group}
        try:
            receipt = self._runtime.confirm_and_execute(request, autonomy=mark)
        except (ValueError, OSError, sqlite3.Error):
            receipt = None
        finally:
            self._commands.discard(request.proposal.parameters)
        recorded = receipt is not None
        if receipt is not None:
            try: self._runtime.command_feedback(result.turn.id, receipt)
            except (ValueError, OSError, sqlite3.Error): recorded = False
            self._autonomy.record(decision, review["capability"], review["action"], str(receipt.state), receipt.message)
        public = decision.public()
        public["receipt"] = None if receipt is None else {"id": receipt.id, "state": receipt.state, "message": receipt.message, "history_recorded": recorded}
        if receipt is None:
            public["receipt_error"] = "Resultado indisponível; confira os dados e a auditoria antes de repetir."
        return {"id": result.turn.id, "status": result.turn.status, "routing": routing, "context_consumed": False, "command": None, "autonomy": public, "response": {"id": result.response.id, "turn_id": result.turn.id, "role": result.response.role, "content": result.response.content, "kind": result.response.kind}}

    def _expire_commands(self):
        if self._commands is None: return
        self._commands._expire()
        for identifier, item in list(self._command_requests.items()):
            if item["expires"] <= time.monotonic():
                self._command_requests.pop(identifier, None)
                self._note_requests.pop(identifier, None)
                self._commands.discard(item["request"].proposal.parameters)
                try:
                    receipt = self._runtime.cancel_request(item["request"], expired=True)
                    self._runtime.command_feedback(item["turn_id"], receipt)
                except (ValueError, OSError, sqlite3.Error): pass

    def _expire_ai_reviews(self):
        if self._ai_providers is None:
            return
        self._ai_providers._expire()
        for identifier, request in list(self._note_requests.items()):
            if request.proposal.capability != "ai_providers":
                continue
            try:
                self._ai_providers.summary(request.proposal.parameters)
            except (ValueError, TypeError, OSError):
                self._note_requests.pop(identifier, None)
                try:
                    self._runtime.cancel_request(request, expired=True)
                except (ValueError, OSError, sqlite3.Error):
                    pass

    def _handler(self):
        outer = self

        class Handler(BaseHTTPRequestHandler):
            server_version = "JarvisLocalAPI/0.1"
            sys_version = ""

            def log_message(self, _format: str, *_args: object) -> None:
                # HTTP headers, including Authorization, must never reach logs.
                return

            def do_GET(self) -> None:
                if not self._authorized():
                    return
                route = urlparse(self.path)
                if route.path == "/v1/local-ai/settings":
                    if outer._local_ai is None:
                        return self._json(HTTPStatus.SERVICE_UNAVAILABLE, {"error": "settings_unavailable"})
                    return self._json(HTTPStatus.OK, outer._local_ai.snapshot())
                if route.path == "/v1/health":
                    return self._json(
                        HTTPStatus.OK,
                        {
                            "status": "ok",
                            "capabilities": [
                                {"name": item.name, "state": item.state, "detail": item.detail}
                                for item in outer._capabilities.snapshot()
                            ],
                        },
                    )
                if route.path == "/v1/projects":
                    if outer._projects is None:
                        return self._json(HTTPStatus.SERVICE_UNAVAILABLE, {"error": "projects_unavailable"})
                    active = outer._projects.active()
                    return self._json(HTTPStatus.OK, {
                        "active_id": active.id,
                        "projects": [{"id": item.id, "name": item.name} for item in outer._projects.list()],
                    })
                if route.path == "/v1/browser":
                    if outer._browser is None:
                        return self._json(HTTPStatus.SERVICE_UNAVAILABLE, {"error": "browser_unavailable"})
                    return self._json(HTTPStatus.OK, outer._browser.status())
                if route.path in {"/v1/knowledge", "/v1/knowledge/candidates"}:
                    # Phase 15.9: reading suggests, nothing is stored without a reviewed confirmation.
                    if outer._knowledge is None:
                        return self._json(HTTPStatus.SERVICE_UNAVAILABLE, {"error": "knowledge_unavailable"})
                    try:
                        value = outer._knowledge.candidates() if route.path.endswith("/candidates") else outer._knowledge.view()
                    except (ValueError, OSError) as error:
                        return self._json(HTTPStatus.UNPROCESSABLE_ENTITY, {"error": "knowledge_invalid", "message": str(error)[:300]})
                    return self._json(HTTPStatus.OK, value)
                if route.path == "/v1/project-notebook":
                    if outer._backups is None:
                        return self._json(HTTPStatus.SERVICE_UNAVAILABLE, {"error": "project_unavailable"})
                    try:
                        return self._json(HTTPStatus.OK, ProjectNotebook(outer._backups.data_dir).read())
                    except (ValueError, OSError):
                        return self._json(HTTPStatus.UNPROCESSABLE_ENTITY, {"error": "invalid_notebook"})
                if route.path == "/v1/conversation":
                    raw_limit = parse_qs(route.query).get("limit", ["100"])[0]
                    try:
                        limit = int(raw_limit)
                        if not 1 <= limit <= 100:
                            raise ValueError
                        messages = outer._runtime.recent_messages(limit)
                    except (TypeError, ValueError):
                        return self._json(HTTPStatus.UNPROCESSABLE_ENTITY, {"error": "invalid_limit"})
                    return self._json(HTTPStatus.OK, {"messages": [
                        {"id": item.id, "turn_id": item.turn_id, "role": item.role, "content": item.content, "kind": item.kind}
                        for item in messages
                    ]})
                if route.path == "/v1/audit":
                    return self._json(HTTPStatus.OK, {"entries": [
                        {"kind": item.kind, "state": item.state, "message": item.message, "occurred_at": item.occurred_at}
                        for item in outer._runtime.recent_activity(100)
                    ]})
                if route.path == "/v1/self":
                    query = parse_qs(route.query)
                    try:
                        days = int(query.get("days", ["30"])[0])
                        return self._json(HTTPStatus.OK, outer._runtime.self_report(days, query.get("zone", ["UTC"])[0]))
                    except ValueError as error:
                        return self._json(HTTPStatus.UNPROCESSABLE_ENTITY, {"error": "invalid_self_request", "message": str(error)[:200] if isinstance(error, UsageInsightsError) else "Escolha de 7 a 90 dias e um fuso válido."})
                if route.path == "/v1/insights":
                    query = parse_qs(route.query)
                    try:
                        days = int(query.get("days", ["30"])[0])
                        return self._json(HTTPStatus.OK, outer._runtime.usage_insights(days, query.get("zone", ["UTC"])[0]))
                    except ValueError as error:
                        return self._json(HTTPStatus.UNPROCESSABLE_ENTITY, {"error": "invalid_insights_request", "message": str(error)[:200] if isinstance(error, UsageInsightsError) else "Escolha de 7 a 90 dias e um fuso válido."})
                if route.path == "/v1/models/catalog":
                    from .model_catalog import catalog

                    return self._json(HTTPStatus.OK, catalog())
                if route.path == "/v1/observability":
                    return self._json(HTTPStatus.OK, outer._runtime.observability_report())
                if route.path == "/v1/autonomy":
                    if outer._autonomy is None:
                        return self._json(HTTPStatus.SERVICE_UNAVAILABLE, {"error": "autonomy_unavailable"})
                    return self._json(HTTPStatus.OK, outer._autonomy.snapshot())
                if route.path == "/v1/rate-limits":
                    if outer._rate_limits is None:
                        return self._json(HTTPStatus.SERVICE_UNAVAILABLE, {"error": "rate_limits_unavailable"})
                    return self._json(HTTPStatus.OK, outer._rate_limits.snapshot())
                if route.path == "/v1/facts":
                    if outer._fact_extractor is None:
                        return self._json(HTTPStatus.SERVICE_UNAVAILABLE, {"error": "fact_extraction_unavailable"})
                    return self._json(HTTPStatus.OK, outer._fact_extractor.status())
                if route.path == "/v1/user-profile":
                    if outer._user_profile is None:
                        return self._json(HTTPStatus.SERVICE_UNAVAILABLE, {"error": "user_profile_unavailable"})
                    snap = outer._user_profile.status()
                    if outer._identity is not None:
                        from .identity import preface as identity_preface
                        ident_text = identity_preface(outer._identity.status()["identity"])
                        snap["combined_preface"] = outer._user_profile.combined_preface(ident_text)
                    return self._json(HTTPStatus.OK, snap)
                if route.path == "/v1/connectors/google/contacts":
                    if outer._connectors is None:
                        return self._json(HTTPStatus.SERVICE_UNAVAILABLE, {"error": "connectors_unavailable"})
                    from .google_contacts_tasks import GoogleContactsTasksError, list_contacts
                    query_params = parse_qs(route.query)
                    cid = query_params.get("connector_id", [None])[0]
                    try:
                        raw_lim = int(query_params.get("limit", ["50"])[0])
                        if not 1 <= raw_lim <= 200:
                            raise ValueError
                        return self._json(HTTPStatus.OK, list_contacts(outer._connectors, connector_id=cid, limit=raw_lim))
                    except (ValueError, GoogleContactsTasksError):
                        return self._json(HTTPStatus.UNPROCESSABLE_ENTITY, {"error": "invalid_contacts_query"})
                if route.path == "/v1/connectors/google/tasks":
                    if outer._connectors is None:
                        return self._json(HTTPStatus.SERVICE_UNAVAILABLE, {"error": "connectors_unavailable"})
                    from .google_contacts_tasks import GoogleContactsTasksError, list_tasks_side_by_side
                    query_params = parse_qs(route.query)
                    cid = query_params.get("connector_id", [None])[0]
                    local_items = outer._tasks.list() if outer._tasks is not None else ()
                    try:
                        raw_lim = int(query_params.get("limit", ["50"])[0])
                        if not 1 <= raw_lim <= 200:
                            raise ValueError
                        return self._json(
                            HTTPStatus.OK,
                            list_tasks_side_by_side(outer._connectors, local_items, connector_id=cid, limit=raw_lim),
                        )
                    except (ValueError, GoogleContactsTasksError):
                        return self._json(HTTPStatus.UNPROCESSABLE_ENTITY, {"error": "invalid_tasks_query"})
                if route.path == "/v1/connectors/feeds/digest":
                    if outer._connectors is None:
                        return self._json(HTTPStatus.SERVICE_UNAVAILABLE, {"error": "connectors_unavailable"})
                    from .feeds_connector import FeedsConnectorError, briefing_feed_digest
                    query_params = parse_qs(route.query)
                    cid = query_params.get("connector_id", [None])[0]
                    try:
                        raw_lim = int(query_params.get("limit", ["20"])[0])
                        return self._json(HTTPStatus.OK, briefing_feed_digest(outer._connectors, connector_id=cid, limit=raw_lim))
                    except (ValueError, FeedsConnectorError):
                        return self._json(HTTPStatus.UNPROCESSABLE_ENTITY, {"error": "invalid_feeds_digest"})
                if route.path == "/v1/connectors/health/overview":
                    if outer._connectors is None:
                        return self._json(HTTPStatus.SERVICE_UNAVAILABLE, {"error": "connectors_unavailable"})
                    from .health_connectors import HealthConnectorError, combined_health_overview
                    query_params = parse_qs(route.query)
                    local_items = []
                    if outer._backups is not None:
                        try:
                            hist = Workouts(outer._backups.data_dir).history(0)
                            if isinstance(hist, dict) and isinstance(hist.get("workouts"), list):
                                local_items = hist["workouts"]
                        except (OSError, ValueError):
                            local_items = []
                    try:
                        raw_lim = int(query_params.get("limit", ["30"])[0])
                        return self._json(
                            HTTPStatus.OK,
                            combined_health_overview(outer._connectors, local_workouts=local_items, limit=raw_lim),
                        )
                    except (ValueError, HealthConnectorError):
                        return self._json(HTTPStatus.UNPROCESSABLE_ENTITY, {"error": "invalid_health_overview"})
                if route.path == "/v1/feedback":
                    ws = outer._feedback_dir()
                    if ws is None:
                        return self._json(HTTPStatus.SERVICE_UNAVAILABLE, {"error": "feedback_unavailable"})
                    from .response_feedback import FeedbackError, ResponseFeedbackStore
                    try:
                        return self._json(HTTPStatus.OK, ResponseFeedbackStore(ws).snapshot())
                    except FeedbackError as exc:
                        return self._json(HTTPStatus.UNPROCESSABLE_ENTITY, {"error": "invalid_feedback", "message": str(exc)[:200]})
                if route.path == "/v1/history":
                    query = parse_qs(route.query)
                    try:
                        flag = query.get("include_skipped", ["false"])[0]
                        if flag not in {"true", "false"}:
                            raise HistoryError("include_skipped deve ser true ou false.")
                        return self._json(HTTPStatus.OK, outer._runtime.execution_history(
                            int(query.get("days", ["7"])[0]), query.get("zone", ["UTC"])[0],
                            state=query.get("state", ["all"])[0], origin=query.get("origin", ["all"])[0],
                            include_skipped=flag == "true", limit=int(query.get("limit", ["100"])[0]),
                        ))
                    except (ValueError, StorageError) as error:
                        return self._json(HTTPStatus.UNPROCESSABLE_ENTITY, {"error": "invalid_history_request", "message": str(error)[:200] if isinstance(error, HistoryError) else "Escolha de 1 a 90 dias, um fuso válido e filtros conhecidos."})
                if route.path == "/v1/undo":
                    if outer._commands is None:
                        return self._json(HTTPStatus.SERVICE_UNAVAILABLE, {"error": "commands_unavailable"})
                    return self._json(HTTPStatus.OK, {"entries": outer._commands.undo_entries(), "ttl_minutes": outer._commands.UNDO_TTL // 60, "depth": outer._commands.UNDO_DEPTH})
                if route.path == "/v1/search":
                    query = parse_qs(route.query).get("q", [""])[0]
                    status = parse_qs(route.query).get("status", ["all"])[0]
                    if outer._notes is None or outer._tasks is None:
                        return self._json(HTTPStatus.SERVICE_UNAVAILABLE, {"error": "search_unavailable"})
                    return self._json(HTTPStatus.OK, {"notes": list(outer._notes.search(query)), "tasks": list(outer._tasks.search(query, status))})
                if route.path == "/v1/memory/search":
                    query = parse_qs(route.query).get("q", [""])[0]
                    if outer._memory is None or outer._notes is None or outer._tasks is None:
                        return self._json(HTTPStatus.SERVICE_UNAVAILABLE, {"error": "memory_unavailable"})
                    try:
                        outer._memory.refresh(outer._notes, outer._tasks, outer._runtime.recent_messages(100), notebook=ProjectNotebook(outer._backups.data_dir) if outer._backups else None)
                        entries = outer._memory.search(query)
                    except (MemoryError, ValueError):
                        return self._json(HTTPStatus.UNPROCESSABLE_ENTITY, {"error": "invalid_memory_query"})
                    return self._json(HTTPStatus.OK, {"entries": [
                        {"id": entry.id, "source": entry.source, "title": entry.title, "excerpt": entry.excerpt}
                        for entry in entries
                    ]})
                if route.path == "/v1/memory/maintenance":
                    if outer._memory is None or outer._backups is None:
                        return self._json(HTTPStatus.SERVICE_UNAVAILABLE, {"error": "memory_unavailable"})
                    try:
                        service = MemoryMaintenance(outer._memory, outer._notes, outer._tasks, outer._runtime, outer._backups.data_dir)
                        return self._json(HTTPStatus.OK, service.info())
                    except (ValueError, OSError, MemoryError):
                        return self._json(HTTPStatus.UNPROCESSABLE_ENTITY, {"error": "invalid_memory_snapshot"})
                if route.path == "/v1/memory/list":
                    return self._memory_list()
                if route.path == "/v1/memory/graph":
                    return self._memory_graph()
                if route.path == "/v1/memory/exclusions":
                    if outer._memory is None: return self._json(HTTPStatus.SERVICE_UNAVAILABLE, {"error": "memory_unavailable"})
                    return self._json(HTTPStatus.OK, {"entry_ids": list(outer._memory.excluded())})
                if route.path == "/v1/memory/settings":
                    if outer._memory is None: return self._json(HTTPStatus.SERVICE_UNAVAILABLE, {"error": "memory_unavailable"})
                    return self._json(HTTPStatus.OK, {"conversation_retention": outer._memory.conversation_retention()})
                if route.path == "/v1/routines":
                    if outer._routines is None: return self._json(HTTPStatus.SERVICE_UNAVAILABLE, {"error": "routines_unavailable"})
                    return self._json(HTTPStatus.OK, {"routines": list(outer._routines.list())})
                if route.path == "/v1/schedules":
                    return self._json(HTTPStatus.OK, {"schedules": outer._routines.schedules() if outer._routines else []})
                if route.path == "/v1/scheduler":
                    service = outer._scheduler_service()
                    if service is None:
                        return self._json(HTTPStatus.SERVICE_UNAVAILABLE, {"error": "scheduler_unavailable"})
                    from .scheduler import SchedulerError
                    try:
                        return self._json(HTTPStatus.OK, service.snapshot())
                    except SchedulerError as exc:
                        return self._json(HTTPStatus.UNPROCESSABLE_ENTITY, {"error": "invalid_scheduler", "message": str(exc)[:300]})
                if route.path == "/v1/briefing/morning":
                    service = outer._morning_briefing_service()
                    if service is None:
                        return self._json(HTTPStatus.SERVICE_UNAVAILABLE, {"error": "briefing_unavailable"})
                    from .morning_briefing import MorningBriefingError
                    query_params = parse_qs(route.query)
                    try:
                        raw_lim = int(query_params.get("limit", ["20"])[0])
                        return self._json(
                            HTTPStatus.OK,
                            {"latest": service.latest(), "history": service.history(limit=raw_lim)},
                        )
                    except (ValueError, MorningBriefingError) as exc:
                        return self._json(HTTPStatus.UNPROCESSABLE_ENTITY, {"error": "invalid_briefing", "message": str(exc)[:300]})
                if route.path == "/v1/agents/templates":
                    from .agent_templates import list_templates
                    return self._json(HTTPStatus.OK, {"templates": list_templates()})
                if route.path == "/v1/service/always-on":
                    service = outer._always_on_service()
                    if service is None:
                        return self._json(HTTPStatus.SERVICE_UNAVAILABLE, {"error": "always_on_unavailable"})
                    from .always_on_service import AlwaysOnServiceError
                    try:
                        return self._json(HTTPStatus.OK, service.status())
                    except AlwaysOnServiceError as exc:
                        return self._json(HTTPStatus.UNPROCESSABLE_ENTITY, {"error": "invalid_always_on", "message": str(exc)[:300]})
                if route.path == "/v1/channels/telegram":
                    service = outer._telegram_channel_service()
                    if service is None:
                        return self._json(HTTPStatus.SERVICE_UNAVAILABLE, {"error": "telegram_channel_unavailable"})
                    from .telegram_channel import TelegramChannelError
                    try:
                        outer._telegram_poller_service()
                        return self._json(HTTPStatus.OK, service.status())
                    except TelegramChannelError as exc:
                        return self._json(HTTPStatus.UNPROCESSABLE_ENTITY, {"error": "invalid_telegram_channel", "message": str(exc)[:300]})
                if route.path == "/v1/agent-mode":
                    service = outer._agent_mode_service()
                    if service is None:
                        return self._json(HTTPStatus.SERVICE_UNAVAILABLE, {"error": "agent_mode_unavailable"})
                    from .agent_mode import AgentModeError
                    try:
                        return self._json(HTTPStatus.OK, service.status())
                    except AgentModeError as exc:
                        return self._json(HTTPStatus.UNPROCESSABLE_ENTITY, {"error": "invalid_agent_mode", "message": str(exc)[:300]})
                if route.path == "/v1/pilot":
                    try:
                        return self._json(HTTPStatus.OK, outer._pilot_service().status())
                    except Exception as exc:
                        return self._json(HTTPStatus.UNPROCESSABLE_ENTITY, {"error": "invalid_pilot", "message": str(exc)[:300]})
                if route.path == "/v1/connectors/periodic":
                    service = outer._connector_periodic_service()
                    if service is None:
                        return self._json(HTTPStatus.SERVICE_UNAVAILABLE, {"error": "connector_periodic_unavailable"})
                    from .connector_periodic import ConnectorPeriodicError
                    try:
                        return self._json(HTTPStatus.OK, service.status())
                    except ConnectorPeriodicError as exc:
                        return self._json(HTTPStatus.UNPROCESSABLE_ENTITY, {"error": "invalid_connector_periodic", "message": str(exc)[:300]})
                if route.path == "/v1/connectors/live":
                    service = outer._connector_live_service()
                    if service is None:
                        return self._json(HTTPStatus.SERVICE_UNAVAILABLE, {"error": "connector_live_unavailable"})
                    from .connector_live import ConnectorLiveError
                    try:
                        return self._json(HTTPStatus.OK, service.status())
                    except ConnectorLiveError as exc:
                        return self._json(HTTPStatus.UNPROCESSABLE_ENTITY, {"error": "invalid_connector_live", "message": str(exc)[:300]})
                if route.path == "/v1/webchat":
                    from .webchat_webhook import render_webchat_html
                    return self._html(HTTPStatus.OK, render_webchat_html())
                if route.path == "/v1/channels/sessions":
                    service = outer._channel_sessions_service()
                    if service is None:
                        return self._json(HTTPStatus.SERVICE_UNAVAILABLE, {"error": "channel_sessions_unavailable"})
                    from .channel_sessions import ChannelSessionError
                    profile_id = parse_qs(route.query).get("profile_id", [""])[0]
                    try:
                        return self._json(HTTPStatus.OK, {"sessions": service.list_sessions(profile_id)})
                    except ChannelSessionError as exc:
                        return self._json(HTTPStatus.UNPROCESSABLE_ENTITY, {"error": "invalid_channel_session", "message": str(exc)[:300]})
                if route.path == "/v1/channels/whatsapp":
                    service = outer._whatsapp_channel_service()
                    if service is None:
                        return self._json(HTTPStatus.SERVICE_UNAVAILABLE, {"error": "whatsapp_unavailable"})
                    from .whatsapp_channel import WhatsAppChannelError
                    try:
                        return self._json(HTTPStatus.OK, service.status())
                    except WhatsAppChannelError as exc:
                        return self._json(HTTPStatus.UNPROCESSABLE_ENTITY, {"error": "invalid_whatsapp_channel", "message": str(exc)[:300]})
                if route.path in {
                    "/v1/channels/discord",
                    "/v1/channels/slack",
                    "/v1/channels/signal",
                    "/v1/channels/matrix",
                    "/v1/channels/teams",
                }:
                    cname = route.path.rsplit("/", 1)[-1]
                    service = outer._owner_channel_service(cname)
                    if service is None:
                        return self._json(HTTPStatus.SERVICE_UNAVAILABLE, {"error": f"{cname}_unavailable"})
                    from .messaging_channel import MessagingChannelError
                    try:
                        return self._json(HTTPStatus.OK, service.status())
                    except MessagingChannelError as exc:
                        return self._json(HTTPStatus.UNPROCESSABLE_ENTITY, {"error": f"invalid_{cname}_channel", "message": str(exc)[:300]})
                if route.path == "/v1/agents/orchestrator":
                    service = outer._tool_orchestrator_service()
                    if service is None:
                        return self._json(HTTPStatus.SERVICE_UNAVAILABLE, {"error": "orchestrator_unavailable"})
                    from .tool_orchestrator import ToolOrchestratorError
                    try:
                        return self._json(HTTPStatus.OK, service.status())
                    except ToolOrchestratorError as exc:
                        return self._json(HTTPStatus.UNPROCESSABLE_ENTITY, {"error": "invalid_orchestrator", "message": str(exc)[:300]})
                if route.path == "/v1/agents/operators":
                    from .scheduled_operators import list_operators
                    return self._json(HTTPStatus.OK, {"operators": list_operators()})
                if route.path == "/v1/workflows/dag":
                    service = outer._dag_workflow_service()
                    if service is None:
                        return self._json(HTTPStatus.SERVICE_UNAVAILABLE, {"error": "dag_unavailable"})
                    from .dag_workflows import DagWorkflowError
                    try:
                        return self._json(HTTPStatus.OK, {"runs": service.history()})
                    except DagWorkflowError as exc:
                        return self._json(HTTPStatus.UNPROCESSABLE_ENTITY, {"error": "invalid_dag", "message": str(exc)[:300]})
                if route.path == "/v1/agents/code-bridge":
                    service = outer._code_bridge_service()
                    if service is None:
                        return self._json(HTTPStatus.SERVICE_UNAVAILABLE, {"error": "code_bridge_unavailable"})
                    from .code_agent_bridge import CodeAgentBridgeError
                    try:
                        return self._json(HTTPStatus.OK, service.status())
                    except CodeAgentBridgeError as exc:
                        return self._json(HTTPStatus.UNPROCESSABLE_ENTITY, {"error": "invalid_code_bridge", "message": str(exc)[:300]})
                if route.path == "/.well-known/agent.json":
                    from .a2a_protocol import A2AProtocolError, build_agent_card
                    try:
                        return self._json(HTTPStatus.OK, build_agent_card(base_url=outer.url, host=outer._host))
                    except A2AProtocolError as exc:
                        return self._json(HTTPStatus.UNPROCESSABLE_ENTITY, {"error": "invalid_a2a_card", "message": str(exc)[:300]})
                if route.path == "/v1/skills/catalog":
                    service = outer._skills_catalog_service()
                    if service is None:
                        return self._json(HTTPStatus.SERVICE_UNAVAILABLE, {"error": "skills_catalog_unavailable"})
                    pid = parse_qs(route.query).get("project_id", [outer._projects.active().id if outer._projects is not None else "default"])[0]
                    return self._json(HTTPStatus.OK, service.list_catalog(pid))
                if route.path == "/v1/skills/benchmarks":
                    service = outer._skills_catalog_service()
                    if service is None:
                        return self._json(HTTPStatus.SERVICE_UNAVAILABLE, {"error": "skills_catalog_unavailable"})
                    pid = parse_qs(route.query).get("project_id", [outer._projects.active().id if outer._projects is not None else "default"])[0]
                    return self._json(HTTPStatus.OK, {"benchmarks": service.list_catalog(pid)["benchmarks"]})
                if route.path == "/v1/tools/voice/status":
                    service = outer._media_code_tools_service()
                    if service is None:
                        return self._json(HTTPStatus.SERVICE_UNAVAILABLE, {"error": "voice_tools_unavailable"})
                    pid = parse_qs(route.query).get("project_id", [outer._projects.active().id if outer._projects is not None else "default"])[0]
                    return self._json(HTTPStatus.OK, service.voice_status(pid))
                if route.path == "/v1/tools/weather":
                    from .weather_fx_tools import WeatherFxToolError
                    params = parse_qs(route.query)
                    city = params.get("city", [None])[0]
                    raw_lat = params.get("lat", [None])[0]
                    raw_lon = params.get("lon", [None])[0]
                    service = outer._weather_fx_tools_service()
                    try:
                        lat_v = None if raw_lat is None else float(raw_lat)
                        lon_v = None if raw_lon is None else float(raw_lon)
                        return self._json(HTTPStatus.OK, service.get_weather(city=city, lat=lat_v, lon=lon_v))
                    except (ValueError, WeatherFxToolError) as exc:
                        return self._json(HTTPStatus.UNPROCESSABLE_ENTITY, {"error": "invalid_weather_query", "message": str(exc)[:300]})
                if route.path == "/v1/tools/fx":
                    from .weather_fx_tools import WeatherFxToolError
                    params = parse_qs(route.query)
                    base = params.get("base", [""])[0]
                    target = params.get("target", [""])[0]
                    raw_amount = params.get("amount", ["1"])[0]
                    service = outer._weather_fx_tools_service()
                    try:
                        return self._json(HTTPStatus.OK, service.get_fx_rate(base=base, target=target, amount=float(raw_amount)))
                    except (ValueError, WeatherFxToolError) as exc:
                        return self._json(HTTPStatus.UNPROCESSABLE_ENTITY, {"error": "invalid_fx_query", "message": str(exc)[:300]})
                if route.path == "/v1/notes":
                    if outer._notes is None:
                        return self._json(HTTPStatus.SERVICE_UNAVAILABLE, {"error": "notes_unavailable"})
                    return self._json(HTTPStatus.OK, {"notes": list(outer._notes.list())})
                if route.path.startswith("/v1/notes/"):
                    if outer._notes is None:
                        return self._json(HTTPStatus.SERVICE_UNAVAILABLE, {"error": "notes_unavailable"})
                    content = outer._notes.read(route.path.removeprefix("/v1/notes/"))
                    if content is None:
                        return self._json(HTTPStatus.NOT_FOUND, {"error": "note_not_found"})
                    return self._json(HTTPStatus.OK, {"content": content})
                if route.path == "/v1/tasks":
                    if outer._tasks is None:
                        return self._json(HTTPStatus.SERVICE_UNAVAILABLE, {"error": "tasks_unavailable"})
                    return self._json(HTTPStatus.OK, {"tasks": list(outer._tasks.list())})
                if route.path == "/v1/vision":
                    if outer._vision is None: return self._json(HTTPStatus.SERVICE_UNAVAILABLE, {"error": "vision_unavailable"})
                    if parse_qs(route.query).get("project_id") != [outer._vision.project_id]: return self._json(HTTPStatus.CONFLICT, {"error": "vision_project_changed"})
                    return self._json(HTTPStatus.OK, outer._vision.status())
                if route.path == "/v1/page-monitors":
                    if outer._page_monitors is None: return self._json(HTTPStatus.SERVICE_UNAVAILABLE, {"error": "page_monitors_unavailable"})
                    if parse_qs(route.query).get("project_id") != [outer._page_monitors.project_id]: return self._json(HTTPStatus.CONFLICT, {"error": "page_monitors_project_changed"})
                    return self._json(HTTPStatus.OK, outer._page_monitors.status())
                if route.path == "/v1/ai-providers/job":
                    service = outer._ai_providers
                    if service is None: return self._json(HTTPStatus.SERVICE_UNAVAILABLE, {"error": "ai_providers_unavailable"})
                    if parse_qs(route.query).get("project_id") != [service.project_id]: return self._json(HTTPStatus.CONFLICT, {"error": "ai_project_changed"})
                    service.drain_audit(outer._runtime.record_scheduled_effect)
                    return self._json(HTTPStatus.OK, service.status())
                if route.path == "/v1/nvidia-consent":
                    service = outer._ai_providers
                    consent = getattr(service, "consent", None) if service is not None else None
                    if consent is None:
                        return self._json(HTTPStatus.SERVICE_UNAVAILABLE, {"error": "consent_unavailable"})
                    if parse_qs(route.query).get("project_id") != [service.project_id]:
                        return self._json(HTTPStatus.CONFLICT, {"error": "ai_project_changed"})
                    try:
                        return self._json(HTTPStatus.OK, consent.snapshot())
                    except (OSError, ValueError) as exc:
                        return self._json(HTTPStatus.UNPROCESSABLE_ENTITY, {"error": "invalid_consent", "message": str(exc)[:300]})
                if route.path == "/v1/ai-providers":
                    if outer._ai_providers is None: return self._json(HTTPStatus.SERVICE_UNAVAILABLE, {"error": "ai_providers_unavailable"})
                    if parse_qs(route.query).get("project_id") != [outer._ai_providers.project_id]: return self._json(HTTPStatus.CONFLICT, {"error": "ai_project_changed"})
                    try:
                        return self._json(HTTPStatus.OK, outer._ai_providers.snapshot())
                    except (OSError, ValueError, TypeError):
                        return self._json(HTTPStatus.UNPROCESSABLE_ENTITY, {"error": "invalid_ai_profiles", "message": "Arquivo de provedores inválido; original preservado."})
                spec = reviewed_status(route.path)
                if spec is not None:
                    service = getattr(outer, spec.attribute)
                    if service is None: return self._json(HTTPStatus.SERVICE_UNAVAILABLE, {"error": spec.unavailable})
                    return self._json(HTTPStatus.OK, service.status())
                if route.path == "/v1/telegram":
                    if outer._telegram is None: return self._json(HTTPStatus.SERVICE_UNAVAILABLE, {"error": "telegram_unavailable"})
                    if parse_qs(route.query).get("project_id") != [outer._telegram.project_id]: return self._json(HTTPStatus.CONFLICT, {"error": "telegram_project_changed"})
                    return self._json(HTTPStatus.OK, outer._telegram.status())
                if route.path == "/v1/calendars":
                    if outer._calendars is None: return self._json(HTTPStatus.SERVICE_UNAVAILABLE, {"error": "calendars_unavailable"})
                    if parse_qs(route.query).get("project_id") != [outer._calendars.project_id]: return self._json(HTTPStatus.CONFLICT, {"error": "calendar_project_changed"})
                    return self._json(HTTPStatus.OK, outer._calendars.status())
                if route.path == "/v1/calendars/reconcile":
                    if outer._calendars is None: return self._json(HTTPStatus.SERVICE_UNAVAILABLE, {"error": "calendars_unavailable"})
                    if outer._agenda is None: return self._json(HTTPStatus.SERVICE_UNAVAILABLE, {"error": "agenda_unavailable"})
                    params = parse_qs(route.query)
                    if params.get("project_id") != [outer._calendars.project_id]: return self._json(HTTPStatus.CONFLICT, {"error": "calendar_project_changed"})
                    provider, snapshot_id = params.get("provider", [""])[0], params.get("snapshot_id", [""])[0]
                    try:
                        local_items = outer._agenda.snapshot()["items"]
                        return self._json(HTTPStatus.OK, outer._calendars.reconcile(provider, snapshot_id, local_items))
                    except (OSError, ValueError, TypeError, KeyError):
                        return self._json(HTTPStatus.UNPROCESSABLE_ENTITY, {"error": "invalid_calendar_reconcile", "message": "Reconciliação indisponível. Confirme uma consulta válida e verifique a agenda local."})
                if route.path == "/v1/research":
                    if outer._research is None: return self._json(HTTPStatus.SERVICE_UNAVAILABLE, {"error": "research_unavailable"})
                    if parse_qs(route.query).get("project_id") != [outer._research.project_id]: return self._json(HTTPStatus.CONFLICT, {"error": "research_project_changed"})
                    return self._json(HTTPStatus.OK, outer._research.status())
                if route.path == "/v1/agenda":
                    if outer._agenda is None: return self._json(HTTPStatus.SERVICE_UNAVAILABLE, {"error": "agenda_unavailable"})
                    try: value = outer._agenda.snapshot()
                    except (OSError, ValueError, TypeError, KeyError): return self._json(HTTPStatus.UNPROCESSABLE_ENTITY, {"error": "invalid_agenda", "message": "Agenda indisponível; arquivo original preservado."})
                    return self._json(HTTPStatus.OK, value)
                if route.path == "/v1/semantic":
                    if outer._semantic is None: return self._json(HTTPStatus.SERVICE_UNAVAILABLE, {"error": "semantic_unavailable"})
                    try: value = outer._semantic.status()
                    except (OSError, ValueError, TypeError, sqlite3.Error, MemoryError): return self._json(HTTPStatus.UNPROCESSABLE_ENTITY, {"error": "invalid_semantic_index"})
                    return self._json(HTTPStatus.OK, value)
                if route.path == "/v1/plan-assistant":
                    if outer._planner is None: return self._json(HTTPStatus.SERVICE_UNAVAILABLE, {"error": "planner_unavailable"})
                    return self._json(HTTPStatus.OK, outer._planner.status())
                if route.path == "/v1/plans":
                    if outer._plans is None or outer._mcp is None: return self._json(HTTPStatus.SERVICE_UNAVAILABLE, {"error": "plans_unavailable"})
                    try:
                        value = outer._plans.snapshot()
                        try: mcp = outer._mcp.snapshot()
                        except (OSError, ValueError, TypeError, KeyError):
                            mcp = {"enabled": False, "catalog": {}, "busy": outer._mcp.busy, "message": "Configuração MCP indisponível; planos continuam consultáveis. Confira Sistema antes de executar.", "last_call": None, "validator_available": False}
                        value["mcp"] = {key: mcp[key] for key in ("enabled", "catalog", "busy", "message", "last_call", "validator_available")}
                    except (OSError, ValueError, TypeError, KeyError): return self._json(HTTPStatus.UNPROCESSABLE_ENTITY, {"error": "invalid_plans"})
                    return self._json(HTTPStatus.OK, value)
                if route.path == "/v1/mcp":
                    if outer._mcp is None: return self._json(HTTPStatus.SERVICE_UNAVAILABLE, {"error": "mcp_unavailable"})
                    try: value = outer._mcp.snapshot()
                    except (OSError, ValueError, TypeError): return self._json(HTTPStatus.UNPROCESSABLE_ENTITY, {"error": "invalid_mcp_config"})
                    return self._json(HTTPStatus.OK, value)
                if route.path.startswith("/v1/apple-health/"):
                    if outer._apple_health is None:
                        return self._json(HTTPStatus.SERVICE_UNAVAILABLE, {"error": "apple_health_unavailable"})
                    query = parse_qs(route.query)
                    try:
                        if route.path.endswith("/status"):
                            value = outer._apple_health.status()
                        elif route.path.endswith("/history"):
                            value = outer._apple_health.history(int(query.get("offset", ["0"])[0]), query.get("filter", [""])[0], query.get("conflicts", ["false"])[0] == "true")
                        elif route.path.endswith("/detail"):
                            value = outer._apple_health.detail(query.get("id", [""])[0])
                        else:
                            return self._json(HTTPStatus.NOT_FOUND, {"error": "not_found"})
                    except (ValueError, TypeError, OSError, sqlite3.Error):
                        return self._json(HTTPStatus.UNPROCESSABLE_ENTITY, {"error": "invalid_health_request"})
                    return self._json(HTTPStatus.OK, value)
                if route.path == "/v1/workouts":
                    if outer._backups is None:
                        return self._json(HTTPStatus.SERVICE_UNAVAILABLE, {"error": "health_unavailable"})
                    try:
                        offset = int(parse_qs(route.query).get("offset", ["0"])[0])
                        return self._json(HTTPStatus.OK, Workouts(outer._backups.data_dir).history(offset))
                    except (ValueError, OSError, TypeError):
                        return self._json(HTTPStatus.UNPROCESSABLE_ENTITY, {"error": "invalid_workout_history"})
                if route.path == "/v1/productivity-hub":
                    if outer._backups is None or outer._tasks is None:
                        return self._json(HTTPStatus.SERVICE_UNAVAILABLE, {"error": "productivity_unavailable"})
                    try:
                        rules = outer._commands.routines.rule_suggestions if outer._commands is not None and outer._commands.routines is not None else None
                        return self._json(HTTPStatus.OK, ProductivityHub(outer._backups.data_dir, outer._tasks, page_alerts=outer._page_monitors.schedules.alerts if outer._page_monitors else None, rules=rules).snapshot())
                    except (ValueError, OSError, KeyError, TypeError):
                        return self._json(HTTPStatus.UNPROCESSABLE_ENTITY, {"error": "invalid_productivity_data"})
                if route.path == "/v1/productivity/external":
                    # Read only and offline: last confirmed calendar query and Telegram messages already read.
                    if outer._backups is None or outer._tasks is None:
                        return self._json(HTTPStatus.SERVICE_UNAVAILABLE, {"error": "productivity_unavailable"})
                    try:
                        focus = ProductivityHub(outer._backups.data_dir, outer._tasks).snapshot()["focus"]
                        report = external_briefing.build(
                            outer._calendars.briefing_sources() if outer._calendars is not None else {},
                            outer._telegram.recent_messages() if outer._telegram is not None else [],
                            focus, now=time.time(), zone=parse_qs(route.query).get("zone", ["UTC"])[0],
                        )
                    except (ValueError, OSError, KeyError, TypeError):
                        return self._json(HTTPStatus.UNPROCESSABLE_ENTITY, {"error": "invalid_external_briefing"})
                    return self._json(HTTPStatus.OK, report)
                if route.path == "/v1/meetings":
                    service = outer._meetings_service()
                    if service is None:
                        return self._json(HTTPStatus.SERVICE_UNAVAILABLE, {"error": "meetings_unavailable"})
                    try:
                        return self._json(HTTPStatus.OK, {"meetings": service.list(), **service.profile_options()})
                    except (ValueError, OSError):
                        return self._json(HTTPStatus.UNPROCESSABLE_ENTITY, {"error": "invalid_meeting"})
                if route.path == "/v1/productivity":
                    if outer._tasks is None:
                        return self._json(HTTPStatus.SERVICE_UNAVAILABLE, {"error": "tasks_unavailable"})
                    return self._json(HTTPStatus.OK, outer._tasks.summary())
                if route.path == "/v1/alerts":
                    if outer._tasks is None: return self._json(HTTPStatus.SERVICE_UNAVAILABLE, {"error": "tasks_unavailable"})
                    return self._json(HTTPStatus.OK, {"alerts": list(outer._tasks.alerts())})
                self._json(HTTPStatus.NOT_FOUND, {"error": "not_found"})

            def do_POST(self) -> None:
                if not self._authorized():
                    return
                route = urlparse(self.path)
                if route.path == "/v1/backups/preview": return self._backup_preview()
                if route.path == "/v1/pdf/read":
                    payload = self._body()
                    if payload is None:
                        return
                    from .pdf_reader import PdfError, read_pdf
                    max_pages = payload.get("max_pages", 50)
                    try:
                        return self._json(HTTPStatus.OK, read_pdf(payload.get("path"), max_pages=max_pages))
                    except PdfError as exc:
                        return self._json(HTTPStatus.UNPROCESSABLE_ENTITY, {"error": "invalid_pdf", "message": str(exc)[:300]})
                if route.path == "/v1/security/scan-secrets":
                    payload = self._body()
                    if payload is None:
                        return
                    text_value = payload.get("text")
                    if not isinstance(text_value, str) or len(text_value) > 200_000:
                        return self._json(
                            HTTPStatus.UNPROCESSABLE_ENTITY,
                            {"error": "invalid_text", "message": "Texto deve ser string até 200.000 caracteres."},
                        )
                    include_pii = bool(payload.get("include_pii", True))
                    want_mask = bool(payload.get("mask", True))
                    from .secret_scanner import mask_secrets, scan_secrets
                    if want_mask:
                        masked_text, findings = mask_secrets(text_value, include_pii=include_pii)
                        return self._json(
                            HTTPStatus.OK,
                            {
                                "masked_text": masked_text,
                                "findings": findings,
                                "has_findings": bool(findings),
                            },
                        )
                    findings = scan_secrets(text_value, include_pii=include_pii)
                    return self._json(
                        HTTPStatus.OK,
                        {"findings": findings, "has_findings": bool(findings)},
                    )
                if route.path == "/v1/security/scan-injection":
                    payload = self._body()
                    if payload is None:
                        return
                    text_value = payload.get("text")
                    source_name = payload.get("source", "external")
                    if (
                        not isinstance(text_value, str)
                        or len(text_value) > 200_000
                        or not isinstance(source_name, str)
                    ):
                        return self._json(
                            HTTPStatus.UNPROCESSABLE_ENTITY,
                            {"error": "invalid_text", "message": "Texto deve ser string até 200.000 caracteres."},
                        )
                    from .prompt_injection import inspect_untrusted_text
                    return self._json(
                        HTTPStatus.OK,
                        inspect_untrusted_text(text_value, source=source_name or "external"),
                    )
                if route.path in {"/v1/local-ai/settings", "/v1/local-ai/test"}:
                    if outer._local_ai is None:
                        return self._json(HTTPStatus.SERVICE_UNAVAILABLE, {"error": "settings_unavailable"})
                    payload = self._body()
                    if payload is None: return
                    try:
                        result = outer._local_ai.test(payload) if route.path.endswith("/test") else outer._local_ai.save(payload)
                    except (ValueError, OllamaError, OSError) as exc:
                        return self._json(HTTPStatus.UNPROCESSABLE_ENTITY, {"error": str(exc)})
                    return self._json(HTTPStatus.OK, result)
                if route.path in {"/v1/autonomy/stop", "/v1/autonomy/settings"}:
                    if outer._autonomy is None:
                        return self._json(HTTPStatus.SERVICE_UNAVAILABLE, {"error": "autonomy_unavailable"})
                    # Stopping needs no body and never fails: it is the safe direction.
                    if route.path.endswith("/stop"):
                        try: length = min(max(int(self.headers.get("Content-Length") or 0), 0), outer._MAX_BODY_BYTES)
                        except ValueError: length = 0
                        if length: self.rfile.read(length)
                        return self._json(HTTPStatus.OK, outer._autonomy.stop())
                    payload = self._body()
                    if payload is None: return
                    try:
                        return self._json(HTTPStatus.OK, outer._autonomy.update(payload))
                    except ValueError as exc:
                        return self._json(HTTPStatus.UNPROCESSABLE_ENTITY, {"error": "invalid_autonomy", "message": str(exc)[:200]})
                if route.path == "/v1/rate-limits/settings":
                    if outer._rate_limits is None:
                        return self._json(HTTPStatus.SERVICE_UNAVAILABLE, {"error": "rate_limits_unavailable"})
                    payload = self._body()
                    if payload is None:
                        return
                    try:
                        return self._json(HTTPStatus.OK, outer._rate_limits.update(payload))
                    except ValueError as exc:
                        return self._json(HTTPStatus.UNPROCESSABLE_ENTITY, {"error": "invalid_rate_limits", "message": str(exc)[:200]})
                if route.path == "/v1/feedback":
                    ws = outer._feedback_dir()
                    if ws is None:
                        return self._json(HTTPStatus.SERVICE_UNAVAILABLE, {"error": "feedback_unavailable"})
                    payload = self._body()
                    if payload is None:
                        return
                    from .response_feedback import FeedbackError, ResponseFeedbackStore
                    try:
                        return self._json(
                            HTTPStatus.OK,
                            ResponseFeedbackStore(ws).record(
                                outer._runtime,
                                message_id=payload.get("message_id"),
                                verdict=payload.get("verdict"),
                                reason=payload.get("reason", ""),
                            ),
                        )
                    except FeedbackError as exc:
                        return self._json(HTTPStatus.UNPROCESSABLE_ENTITY, {"error": "invalid_feedback", "message": str(exc)[:200]})
                if route.path == "/v1/documents/search":
                    if outer._documents is None:
                        return self._json(HTTPStatus.SERVICE_UNAVAILABLE, {"error": "documents_unavailable"})
                    payload = self._body()
                    if payload is None:
                        return
                    from .hybrid_search import DocumentIndexError, HybridSearch
                    searcher = HybridSearch(outer._documents, memory=outer._memory, semantic=outer._semantic)
                    try:
                        return self._json(
                            HTTPStatus.OK,
                            searcher.search(
                                str(payload.get("query") or ""),
                                limit=payload.get("limit", 10),
                                bm25_weight=payload.get("bm25_weight", 0.5),
                                dense_weight=payload.get("dense_weight", 0.5),
                                use_dense=bool(payload.get("use_dense", False)),
                                profile_id=payload.get("profile_id"),
                            ),
                        )
                    except (ValueError, DocumentIndexError) as exc:
                        return self._json(HTTPStatus.UNPROCESSABLE_ENTITY, {"error": "invalid_search", "message": str(exc)[:300]})
                if route.path == "/v1/knowledge/sql":
                    payload = self._body()
                    if payload is None:
                        return
                    if not isinstance(payload, dict):
                        return self._json(HTTPStatus.UNPROCESSABLE_ENTITY, {"error": "invalid_sql_query"})
                    target_name = str(payload.get("target") or "documents")
                    if target_name == "documents":
                        if outer._documents is None:
                            return self._json(HTTPStatus.SERVICE_UNAVAILABLE, {"error": "documents_unavailable"})
                        db_target = outer._documents.db_path
                    elif target_name == "memory":
                        if outer._memory is None:
                            return self._json(HTTPStatus.SERVICE_UNAVAILABLE, {"error": "memory_unavailable"})
                        db_target = outer._memory.path
                    else:
                        return self._json(HTTPStatus.UNPROCESSABLE_ENTITY, {"error": "invalid_sql_target"})
                    from .knowledge_query import KnowledgeQueryError, run_readonly_sql
                    try:
                        return self._json(
                            HTTPStatus.OK,
                            run_readonly_sql(
                                db_target,
                                payload.get("sql", ""),
                                max_rows=payload.get("max_rows", 50),
                            ),
                        )
                    except (ValueError, KnowledgeQueryError) as exc:
                        return self._json(HTTPStatus.UNPROCESSABLE_ENTITY, {"error": "invalid_sql_query", "message": str(exc)[:300]})
                if route.path == "/v1/knowledge/scan":
                    if outer._documents is None:
                        return self._json(HTTPStatus.SERVICE_UNAVAILABLE, {"error": "documents_unavailable"})
                    payload = self._body()
                    if payload is None:
                        return
                    if not isinstance(payload, dict):
                        return self._json(HTTPStatus.UNPROCESSABLE_ENTITY, {"error": "invalid_semantic_scan"})
                    from .knowledge_query import KnowledgeQueryError, semantic_scan_chunks
                    try:
                        return self._json(
                            HTTPStatus.OK,
                            semantic_scan_chunks(
                                outer._documents,
                                payload.get("query", ""),
                                ai_providers=outer._ai_providers,
                                semantic=outer._semantic,
                                profile_id=payload.get("profile_id"),
                                use_dense=bool(payload.get("use_dense", False)),
                                max_chunks=payload.get("max_chunks", 20),
                            ),
                        )
                    except (ValueError, KnowledgeQueryError) as exc:
                        return self._json(HTTPStatus.UNPROCESSABLE_ENTITY, {"error": "invalid_semantic_scan", "message": str(exc)[:300]})
                if route.path == "/v1/conversation/summary":
                    payload = self._body()
                    if payload is None:
                        return
                    if not isinstance(payload, dict):
                        return self._json(HTTPStatus.UNPROCESSABLE_ENTITY, {"error": "invalid_session_summary"})
                    raw_limit = payload.get("limit", 100)
                    if isinstance(raw_limit, bool) or not isinstance(raw_limit, int) or not 1 <= raw_limit <= 200:
                        return self._json(HTTPStatus.UNPROCESSABLE_ENTITY, {"error": "invalid_session_summary"})
                    from .session_summary import SessionSummaryError, summarize_session
                    try:
                        messages = outer._runtime.recent_messages(raw_limit)
                        result = summarize_session(
                            messages,
                            token_threshold=payload.get("token_threshold", 4000),
                            keep_recent=payload.get("keep_recent", 8),
                            max_summary_chars=payload.get("max_summary_chars", 2400),
                        )
                    except (ValueError, SessionSummaryError) as exc:
                        return self._json(HTTPStatus.UNPROCESSABLE_ENTITY, {"error": "invalid_session_summary", "message": str(exc)[:300]})
                    return self._json(HTTPStatus.OK, result)
                if route.path == "/v1/connectors/search":
                    if outer._connectors is None:
                        return self._json(HTTPStatus.SERVICE_UNAVAILABLE, {"error": "connectors_unavailable"})
                    payload = self._body()
                    if payload is None:
                        return
                    if not isinstance(payload, dict):
                        return self._json(HTTPStatus.UNPROCESSABLE_ENTITY, {"error": "invalid_connector_search"})
                    from .connector_sync import ConnectorSyncError
                    try:
                        items = outer._connectors.search(
                            payload.get("query", ""),
                            connector_id=payload.get("connector_id"),
                            limit=payload.get("limit", 20),
                        )
                        return self._json(HTTPStatus.OK, {"results": items, "untrusted_content": True})
                    except (ValueError, ConnectorSyncError) as exc:
                        return self._json(HTTPStatus.UNPROCESSABLE_ENTITY, {"error": "invalid_connector_search", "message": str(exc)[:300]})
                if route.path == "/v1/connectors/gmail/summary":
                    if outer._connectors is None:
                        return self._json(HTTPStatus.SERVICE_UNAVAILABLE, {"error": "connectors_unavailable"})
                    payload = self._body()
                    if payload is None:
                        return
                    if not isinstance(payload, dict):
                        return self._json(HTTPStatus.UNPROCESSABLE_ENTITY, {"error": "invalid_gmail_summary"})
                    from .gmail_connector import GmailConnectorError, summarize_inbox
                    try:
                        return self._json(
                            HTTPStatus.OK,
                            summarize_inbox(
                                outer._connectors,
                                str(payload.get("connector_id") or ""),
                                limit=payload.get("limit", 20),
                            ),
                        )
                    except (ValueError, GmailConnectorError) as exc:
                        return self._json(HTTPStatus.UNPROCESSABLE_ENTITY, {"error": "invalid_gmail_summary", "message": str(exc)[:300]})
                if route.path == "/v1/connectors/outlook/summary":
                    if outer._connectors is None:
                        return self._json(HTTPStatus.SERVICE_UNAVAILABLE, {"error": "connectors_unavailable"})
                    payload = self._body()
                    if payload is None:
                        return
                    if not isinstance(payload, dict):
                        return self._json(HTTPStatus.UNPROCESSABLE_ENTITY, {"error": "invalid_outlook_summary"})
                    from .outlook_mail_connector import OutlookMailError, summarize_outlook_inbox
                    try:
                        return self._json(
                            HTTPStatus.OK,
                            summarize_outlook_inbox(
                                outer._connectors,
                                str(payload.get("connector_id") or ""),
                                limit=payload.get("limit", 20),
                            ),
                        )
                    except (ValueError, OutlookMailError) as exc:
                        return self._json(HTTPStatus.UNPROCESSABLE_ENTITY, {"error": "invalid_outlook_summary", "message": str(exc)[:300]})
                if route.path == "/v1/connectors/gdrive/files":
                    if outer._connectors is None:
                        return self._json(HTTPStatus.SERVICE_UNAVAILABLE, {"error": "connectors_unavailable"})
                    payload = self._body()
                    if payload is None:
                        return
                    if not isinstance(payload, dict):
                        return self._json(HTTPStatus.UNPROCESSABLE_ENTITY, {"error": "invalid_gdrive_query"})
                    from .gdrive_connector import GDriveConnectorError, list_synced_drive_files
                    try:
                        return self._json(
                            HTTPStatus.OK,
                            list_synced_drive_files(
                                outer._connectors,
                                str(payload.get("connector_id") or ""),
                                limit=payload.get("limit", 50),
                            ),
                        )
                    except (ValueError, GDriveConnectorError) as exc:
                        return self._json(HTTPStatus.UNPROCESSABLE_ENTITY, {"error": "invalid_gdrive_query", "message": str(exc)[:300]})
                if route.path == "/v1/connectors/obsidian/sync":
                    if outer._connectors is None:
                        return self._json(HTTPStatus.SERVICE_UNAVAILABLE, {"error": "connectors_unavailable"})
                    payload = self._body()
                    if payload is None:
                        return
                    if not isinstance(payload, dict):
                        return self._json(HTTPStatus.UNPROCESSABLE_ENTITY, {"error": "invalid_obsidian_sync"})
                    from .obsidian_connector import ObsidianConnectorError, sync_obsidian_vault
                    try:
                        return self._json(
                            HTTPStatus.OK,
                            sync_obsidian_vault(
                                outer._connectors,
                                str(payload.get("connector_id") or ""),
                                payload.get("vault_path", ""),
                                max_files=payload.get("max_files", 500),
                            ),
                        )
                    except (ValueError, ObsidianConnectorError) as exc:
                        return self._json(HTTPStatus.UNPROCESSABLE_ENTITY, {"error": "invalid_obsidian_sync", "message": str(exc)[:300]})
                if route.path == "/v1/connectors/notion/pages":
                    if outer._connectors is None:
                        return self._json(HTTPStatus.SERVICE_UNAVAILABLE, {"error": "connectors_unavailable"})
                    payload = self._body()
                    if payload is None:
                        return
                    if not isinstance(payload, dict):
                        return self._json(HTTPStatus.UNPROCESSABLE_ENTITY, {"error": "invalid_notion_query"})
                    from .notion_connector import NotionConnectorError, list_synced_notion_pages
                    try:
                        return self._json(
                            HTTPStatus.OK,
                            list_synced_notion_pages(
                                outer._connectors,
                                str(payload.get("connector_id") or ""),
                                limit=payload.get("limit", 50),
                            ),
                        )
                    except (ValueError, NotionConnectorError) as exc:
                        return self._json(HTTPStatus.UNPROCESSABLE_ENTITY, {"error": "invalid_notion_query", "message": str(exc)[:300]})
                if route.path == "/v1/connectors/apple-notes/import":
                    if outer._connectors is None:
                        return self._json(HTTPStatus.SERVICE_UNAVAILABLE, {"error": "connectors_unavailable"})
                    payload = self._body()
                    if payload is None:
                        return
                    if not isinstance(payload, dict):
                        return self._json(HTTPStatus.UNPROCESSABLE_ENTITY, {"error": "invalid_apple_notes_import"})
                    from .apple_notes_connector import AppleNotesConnectorError, sync_apple_notes_export
                    try:
                        return self._json(
                            HTTPStatus.OK,
                            sync_apple_notes_export(
                                outer._connectors,
                                str(payload.get("connector_id") or ""),
                                payload.get("export_path", ""),
                                max_notes=payload.get("max_notes", 500),
                            ),
                        )
                    except (ValueError, AppleNotesConnectorError) as exc:
                        return self._json(HTTPStatus.UNPROCESSABLE_ENTITY, {"error": "invalid_apple_notes_import", "message": str(exc)[:300]})
                if route.path == "/v1/connectors/work/items":
                    if outer._connectors is None:
                        return self._json(HTTPStatus.SERVICE_UNAVAILABLE, {"error": "connectors_unavailable"})
                    payload = self._body()
                    if payload is None:
                        return
                    if not isinstance(payload, dict):
                        return self._json(HTTPStatus.UNPROCESSABLE_ENTITY, {"error": "invalid_work_query"})
                    from .work_connectors import WorkConnectorError, list_work_items
                    try:
                        return self._json(
                            HTTPStatus.OK,
                            list_work_items(
                                outer._connectors,
                                str(payload.get("connector_id") or ""),
                                limit=payload.get("limit", 50),
                            ),
                        )
                    except (ValueError, WorkConnectorError) as exc:
                        return self._json(HTTPStatus.UNPROCESSABLE_ENTITY, {"error": "invalid_work_query", "message": str(exc)[:300]})
                if route.path == "/v1/connectors/music/snapshot":
                    if outer._connectors is None:
                        return self._json(HTTPStatus.SERVICE_UNAVAILABLE, {"error": "connectors_unavailable"})
                    payload = self._body()
                    if payload is None:
                        return
                    if not isinstance(payload, dict):
                        return self._json(HTTPStatus.UNPROCESSABLE_ENTITY, {"error": "invalid_music_snapshot"})
                    from .music_connectors import MusicConnectorError, music_snapshot
                    try:
                        return self._json(
                            HTTPStatus.OK,
                            music_snapshot(
                                outer._connectors,
                                str(payload.get("connector_id") or ""),
                                limit=payload.get("limit", 20),
                            ),
                        )
                    except (ValueError, MusicConnectorError) as exc:
                        return self._json(HTTPStatus.UNPROCESSABLE_ENTITY, {"error": "invalid_music_snapshot", "message": str(exc)[:300]})
                if route.path == "/v1/scheduler/tasks":
                    service = outer._scheduler_service()
                    if service is None:
                        return self._json(HTTPStatus.SERVICE_UNAVAILABLE, {"error": "scheduler_unavailable"})
                    payload = self._body()
                    if payload is None:
                        return
                    if not isinstance(payload, dict):
                        return self._json(HTTPStatus.UNPROCESSABLE_ENTITY, {"error": "invalid_scheduler_task"})
                    from .scheduler import SchedulerError
                    try:
                        parameters = payload.get("parameters")
                        if (
                            payload.get("capability") == "command_routines"
                            and payload.get("action") == "run"
                        ):
                            parameters = dict(parameters) if isinstance(parameters, dict) else {}
                            routines = (
                                getattr(outer._commands, "routines", None)
                                if outer._commands
                                else None
                            )
                            routine = (
                                routines.find_routine(str(parameters.get("name") or ""))
                                if routines is not None
                                else None
                            )
                            if routine is None:
                                raise ValueError("Rotina agendada não encontrada.")
                            from .command_routines import fingerprint
                            parameters["approved_once"] = True
                            parameters["routine_fingerprint"] = fingerprint(routine)
                        created = service.create_task(
                            payload.get("name", ""),
                            payload.get("kind", ""),
                            capability=payload.get("capability", ""),
                            action=payload.get("action", ""),
                            sub=payload.get("sub"),
                            parameters=parameters,
                            run_at=payload.get("run_at"),
                            interval_seconds=payload.get("interval_seconds"),
                            cron=payload.get("cron"),
                            zone=payload.get("zone", "UTC"),
                            origin=payload.get("origin", "user"),
                        )
                        return self._json(HTTPStatus.CREATED, created)
                    except (ValueError, SchedulerError) as exc:
                        return self._json(HTTPStatus.UNPROCESSABLE_ENTITY, {"error": "invalid_scheduler_task", "message": str(exc)[:300]})
                if route.path == "/v1/scheduler/pause":
                    service = outer._scheduler_service()
                    if service is None:
                        return self._json(HTTPStatus.SERVICE_UNAVAILABLE, {"error": "scheduler_unavailable"})
                    payload = self._body()
                    if payload is None:
                        return
                    from .scheduler import SchedulerError
                    try:
                        return self._json(HTTPStatus.OK, service.pause_task(payload.get("task_id", "") if isinstance(payload, dict) else ""))
                    except (ValueError, SchedulerError) as exc:
                        return self._json(HTTPStatus.UNPROCESSABLE_ENTITY, {"error": "invalid_scheduler_task", "message": str(exc)[:300]})
                if route.path == "/v1/scheduler/resume":
                    service = outer._scheduler_service()
                    if service is None:
                        return self._json(HTTPStatus.SERVICE_UNAVAILABLE, {"error": "scheduler_unavailable"})
                    payload = self._body()
                    if payload is None:
                        return
                    from .scheduler import SchedulerError
                    try:
                        return self._json(HTTPStatus.OK, service.resume_task(payload.get("task_id", "") if isinstance(payload, dict) else ""))
                    except (ValueError, SchedulerError) as exc:
                        return self._json(HTTPStatus.UNPROCESSABLE_ENTITY, {"error": "invalid_scheduler_task", "message": str(exc)[:300]})
                if route.path == "/v1/scheduler/delete":
                    service = outer._scheduler_service()
                    if service is None:
                        return self._json(HTTPStatus.SERVICE_UNAVAILABLE, {"error": "scheduler_unavailable"})
                    payload = self._body()
                    if payload is None:
                        return
                    from .scheduler import SchedulerError
                    try:
                        return self._json(HTTPStatus.OK, service.delete_task(payload.get("task_id", "") if isinstance(payload, dict) else ""))
                    except (ValueError, SchedulerError) as exc:
                        return self._json(HTTPStatus.UNPROCESSABLE_ENTITY, {"error": "invalid_scheduler_task", "message": str(exc)[:300]})
                if route.path == "/v1/scheduler/tick":
                    service = outer._scheduler_service()
                    if service is None:
                        return self._json(HTTPStatus.SERVICE_UNAVAILABLE, {"error": "scheduler_unavailable"})
                    payload = self._body()
                    if payload is None:
                        return
                    from .scheduler import SchedulerError
                    try:
                        now_val = payload.get("now") if isinstance(payload, dict) else None
                        return self._json(HTTPStatus.OK, {"outcomes": service.run_due(now=now_val)})
                    except (ValueError, SchedulerError) as exc:
                        return self._json(HTTPStatus.UNPROCESSABLE_ENTITY, {"error": "invalid_scheduler_tick", "message": str(exc)[:300]})
                if route.path == "/v1/briefing/morning/generate":
                    service = outer._morning_briefing_service()
                    if service is None:
                        return self._json(HTTPStatus.SERVICE_UNAVAILABLE, {"error": "briefing_unavailable"})
                    payload = self._body()
                    if payload is None:
                        return
                    if not isinstance(payload, dict):
                        return self._json(HTTPStatus.UNPROCESSABLE_ENTITY, {"error": "invalid_briefing"})
                    from .morning_briefing import MorningBriefingError
                    try:
                        entry = service.generate(
                            zone=payload.get("zone", "UTC"),
                            sources=payload.get("sources"),
                            synthesize_audio=bool(payload.get("synthesize_audio", False)),
                        )
                        return self._json(HTTPStatus.CREATED, entry)
                    except (ValueError, MorningBriefingError) as exc:
                        return self._json(HTTPStatus.UNPROCESSABLE_ENTITY, {"error": "invalid_briefing", "message": str(exc)[:300]})
                if route.path == "/v1/agents/templates/plan":
                    payload = self._body()
                    if payload is None:
                        return
                    if not isinstance(payload, dict):
                        return self._json(HTTPStatus.UNPROCESSABLE_ENTITY, {"error": "invalid_agent_template"})
                    from .agent_templates import AgentTemplateError, build_template_plan
                    try:
                        plan = build_template_plan(
                            payload.get("template_id", ""),
                            goal=payload.get("goal", ""),
                            context=payload.get("context", ""),
                        )
                        return self._json(HTTPStatus.OK, plan)
                    except (ValueError, AgentTemplateError) as exc:
                        return self._json(HTTPStatus.UNPROCESSABLE_ENTITY, {"error": "invalid_agent_template", "message": str(exc)[:300]})
                if route.path == "/v1/service/always-on/preview":
                    service = outer._always_on_service()
                    if service is None:
                        return self._json(HTTPStatus.SERVICE_UNAVAILABLE, {"error": "always_on_unavailable"})
                    payload = self._body()
                    if payload is None:
                        return
                    if not isinstance(payload, dict):
                        return self._json(HTTPStatus.UNPROCESSABLE_ENTITY, {"error": "invalid_always_on"})
                    from .always_on_service import AlwaysOnServiceError
                    try:
                        return self._json(HTTPStatus.OK, service.prepare(payload.get("action", ""), payload))
                    except (ValueError, AlwaysOnServiceError) as exc:
                        return self._json(HTTPStatus.UNPROCESSABLE_ENTITY, {"error": "invalid_always_on", "message": str(exc)[:300]})
                if route.path == "/v1/service/always-on/confirm":
                    service = outer._always_on_service()
                    if service is None:
                        return self._json(HTTPStatus.SERVICE_UNAVAILABLE, {"error": "always_on_unavailable"})
                    payload = self._body()
                    if payload is None:
                        return
                    if not isinstance(payload, dict):
                        return self._json(HTTPStatus.UNPROCESSABLE_ENTITY, {"error": "invalid_always_on"})
                    from .always_on_service import AlwaysOnServiceError
                    try:
                        return self._json(
                            HTTPStatus.OK,
                            service.confirm(payload.get("request_id", ""), payload.get("payload_hash", "")),
                        )
                    except (ValueError, AlwaysOnServiceError) as exc:
                        return self._json(HTTPStatus.UNPROCESSABLE_ENTITY, {"error": "invalid_always_on", "message": str(exc)[:300]})
                if route.path == "/v1/service/always-on/stop":
                    service = outer._always_on_service()
                    if service is None:
                        return self._json(HTTPStatus.SERVICE_UNAVAILABLE, {"error": "always_on_unavailable"})
                    payload = self._body()
                    if payload is None:
                        return
                    from .always_on_service import AlwaysOnServiceError
                    try:
                        reason = payload.get("reason", "user_stop") if isinstance(payload, dict) else "user_stop"
                        return self._json(HTTPStatus.OK, service.stop_all(reason))
                    except (ValueError, AlwaysOnServiceError) as exc:
                        return self._json(HTTPStatus.UNPROCESSABLE_ENTITY, {"error": "invalid_always_on", "message": str(exc)[:300]})
                if route.path == "/v1/channels/telegram/configure":
                    service = outer._telegram_channel_service()
                    if service is None:
                        return self._json(HTTPStatus.SERVICE_UNAVAILABLE, {"error": "telegram_channel_unavailable"})
                    payload = self._body()
                    if payload is None:
                        return
                    if not isinstance(payload, dict):
                        return self._json(HTTPStatus.UNPROCESSABLE_ENTITY, {"error": "invalid_telegram_channel"})
                    from .telegram_channel import TelegramChannelError
                    try:
                        return self._json(
                            HTTPStatus.OK,
                            service.configure(
                                owner_chat_id=payload.get("owner_chat_id", ""),
                                enabled=payload.get("enabled", True),
                                owner_autonomy_enabled=payload.get("owner_autonomy_enabled", False),
                            ),
                        )
                    except (ValueError, TelegramChannelError) as exc:
                        return self._json(HTTPStatus.UNPROCESSABLE_ENTITY, {"error": "invalid_telegram_channel", "message": str(exc)[:300]})
                if route.path == "/v1/channels/telegram/pair":
                    service = outer._telegram_channel_service()
                    if service is None:
                        return self._json(HTTPStatus.SERVICE_UNAVAILABLE, {"error": "telegram_channel_unavailable"})
                    payload = self._body()
                    if payload is None:
                        return
                    from .telegram_channel import TelegramChannelError
                    try:
                        action = payload.get("action") if isinstance(payload, dict) else None
                        if action == "start":
                            outer._telegram_poller_service()
                            started = service.start_pairing()
                            service.set_polling(True)
                            return self._json(HTTPStatus.OK, {**service.status(), "pairing_code": started.get("pairing_code")})
                        if action == "cancel":
                            return self._json(HTTPStatus.OK, service.cancel_pairing())
                        if action == "unpair":
                            return self._json(HTTPStatus.OK, service.unpair())
                        if action == "polling":
                            outer._telegram_poller_service()
                            return self._json(HTTPStatus.OK, service.set_polling(bool(payload.get("enabled"))))
                        if action == "zone":
                            return self._json(HTTPStatus.OK, service.set_time_zone(str(payload.get("time_zone") or "")))
                        if action == "dismiss":
                            return self._json(HTTPStatus.OK, service.dismiss_proposal(str(payload.get("proposal_id") or "")))
                        if action == "confirm":
                            approval_id = str(payload.get("approval_id") or "")
                            if approval_id in outer._agent_pending:
                                result = outer._confirm_agent_pending(approval_id)
                                service.dismiss_proposal(approval_id)
                                return self._json(
                                    HTTPStatus.OK,
                                    {
                                        "state": str((result or {}).get("state") or "confirmed"),
                                        "message": str((result or {}).get("message") or "Ação do agente confirmada."),
                                        **service.status(),
                                    },
                                )
                            item = outer._command_requests.get(approval_id)
                            request = outer._note_requests.get(approval_id)
                            if item is None or request is None:
                                return self._json(HTTPStatus.UNPROCESSABLE_ENTITY, {"error": "invalid_telegram_channel", "message": "Proposta expirada. Peça de novo no Telegram."})
                            receipt = outer._runtime.confirm_and_execute(request)
                            outer._command_requests.pop(approval_id, None)
                            outer._note_requests.pop(approval_id, None)
                            if outer._commands is not None:
                                outer._commands.discard({"request_id": request.proposal.parameters.get("request_id"), "payload_hash": request.proposal.parameters.get("payload_hash")})
                            service.dismiss_proposal(approval_id)
                            return self._json(HTTPStatus.OK, {"state": str(receipt.state), "message": receipt.message, **service.status()})
                        return self._json(HTTPStatus.UNPROCESSABLE_ENTITY, {"error": "invalid_telegram_channel"})
                    except (ValueError, TelegramChannelError) as exc:
                        return self._json(HTTPStatus.UNPROCESSABLE_ENTITY, {"error": "invalid_telegram_channel", "message": str(exc)[:300]})
                if route.path == "/v1/connectors/live/connect":
                    service = outer._connector_live_service()
                    if service is None:
                        return self._json(HTTPStatus.SERVICE_UNAVAILABLE, {"error": "connector_live_unavailable"})
                    payload = self._body()
                    if payload is None:
                        return
                    from .connector_live import ConnectorLiveError
                    try:
                        kind = payload.get("kind") if isinstance(payload, dict) else None
                        if kind in {"gmail", "google_drive"}:
                            return self._json(HTTPStatus.OK, service.connect_google(kind, payload))
                        if kind == "notion":
                            return self._json(HTTPStatus.OK, service.connect_notion(payload))
                        return self._json(HTTPStatus.UNPROCESSABLE_ENTITY, {"error": "invalid_connector_live"})
                    except (ValueError, ConnectorLiveError) as exc:
                        return self._json(HTTPStatus.UNPROCESSABLE_ENTITY, {"error": "invalid_connector_live", "message": str(exc)[:300]})
                if route.path == "/v1/connectors/live/auth-url":
                    service = outer._connector_live_service()
                    if service is None:
                        return self._json(HTTPStatus.SERVICE_UNAVAILABLE, {"error": "connector_live_unavailable"})
                    payload = self._body()
                    if payload is None:
                        return
                    return self._json(HTTPStatus.OK, service.auth_url(str((payload or {}).get("kind") or "")))
                if route.path == "/v1/connectors/live/sync":
                    service = outer._connector_live_service()
                    if service is None:
                        return self._json(HTTPStatus.SERVICE_UNAVAILABLE, {"error": "connector_live_unavailable"})
                    payload = self._body()
                    if payload is None:
                        return
                    from .connector_live import ConnectorLiveError
                    try:
                        return self._json(HTTPStatus.OK, service.sync(str(payload.get("kind") or "")))
                    except (ValueError, ConnectorLiveError) as exc:
                        return self._json(HTTPStatus.UNPROCESSABLE_ENTITY, {"error": "invalid_connector_live", "message": str(exc)[:300]})
                if route.path == "/v1/agent-mode/settings":
                    service = outer._agent_mode_service()
                    if service is None:
                        return self._json(HTTPStatus.SERVICE_UNAVAILABLE, {"error": "agent_mode_unavailable"})
                    payload = self._body()
                    if payload is None:
                        return
                    from .agent_mode import AgentModeError
                    try:
                        return self._json(HTTPStatus.OK, service.configure(payload if isinstance(payload, dict) else {}))
                    except (ValueError, AgentModeError) as exc:
                        return self._json(HTTPStatus.UNPROCESSABLE_ENTITY, {"error": "invalid_agent_mode", "message": str(exc)[:300]})
                if route.path == "/v1/agent-mode/pending":
                    payload = self._body()
                    if payload is None:
                        return
                    try:
                        action = str((payload or {}).get("action") or "")
                        identifier = str((payload or {}).get("id") or "")
                        if action == "dismiss":
                            outer._agent_pending.pop(identifier, None)
                            return self._json(HTTPStatus.OK, {"dismissed": True})
                        if action == "confirm":
                            result = outer._confirm_agent_pending(identifier)
                            return self._json(HTTPStatus.OK, result if isinstance(result, dict) else {"result": result})
                        return self._json(HTTPStatus.UNPROCESSABLE_ENTITY, {"error": "invalid_agent_pending"})
                    except ValueError as exc:
                        return self._json(HTTPStatus.UNPROCESSABLE_ENTITY, {"error": "invalid_agent_pending", "message": str(exc)[:300]})
                if route.path == "/v1/pilot/action":
                    payload = self._body()
                    if payload is None:
                        return
                    from .pilot import PilotError
                    try:
                        pilot = outer._pilot_service()
                        action = str((payload or {}).get("action") or "")
                        if action == "propose":
                            return self._json(HTTPStatus.OK, pilot.propose(str(payload.get("goal") or "")))
                        if action == "select_window":
                            return self._json(
                                HTTPStatus.OK,
                                pilot.select_window(
                                    str(payload.get("session_id") or ""),
                                    payload.get("window_id"),
                                ),
                            )
                        if action == "approve":
                            return self._json(
                                HTTPStatus.OK,
                                pilot.approve(
                                    str(payload.get("session_id") or ""),
                                    payload.get("window_id"),
                                ),
                            )
                        if action == "confirm":
                            return self._json(
                                HTTPStatus.OK,
                                pilot.confirm_pending(str(payload.get("session_id") or "")),
                            )
                        if action == "run":
                            return self._json(
                                HTTPStatus.OK,
                                pilot.run(str(payload.get("session_id") or "")),
                            )
                        if action == "stop":
                            return self._json(HTTPStatus.OK, pilot.stop(str(payload.get("reason") or "painel")))
                        if action in {"click", "type", "move"}:
                            return self._json(
                                HTTPStatus.OK,
                                pilot.act(
                                    str(payload.get("session_id") or ""),
                                    action,
                                    payload.get("target") if isinstance(payload.get("target"), dict) else {},
                                ),
                            )
                        return self._json(HTTPStatus.UNPROCESSABLE_ENTITY, {"error": "invalid_pilot"})
                    except (ValueError, PilotError) as exc:
                        return self._json(HTTPStatus.UNPROCESSABLE_ENTITY, {"error": "invalid_pilot", "message": str(exc)[:300]})
                if route.path == "/v1/connectors/periodic/settings":
                    service = outer._connector_periodic_service()
                    if service is None:
                        return self._json(HTTPStatus.SERVICE_UNAVAILABLE, {"error": "connector_periodic_unavailable"})
                    payload = self._body()
                    if payload is None:
                        return
                    from .connector_periodic import ConnectorPeriodicError
                    try:
                        return self._json(HTTPStatus.OK, service.configure(payload if isinstance(payload, dict) else {}))
                    except (ValueError, ConnectorPeriodicError) as exc:
                        return self._json(HTTPStatus.UNPROCESSABLE_ENTITY, {"error": "invalid_connector_periodic", "message": str(exc)[:300]})
                if route.path == "/v1/connectors/periodic/connect":
                    service = outer._connector_periodic_service()
                    if service is None:
                        return self._json(HTTPStatus.SERVICE_UNAVAILABLE, {"error": "connector_periodic_unavailable"})
                    payload = self._body()
                    if payload is None:
                        return
                    from .connector_periodic import ConnectorPeriodicError
                    try:
                        return self._json(
                            HTTPStatus.OK,
                            service.connect_token(str(payload.get("kind") or ""), str(payload.get("token") or "")),
                        )
                    except (ValueError, ConnectorPeriodicError) as exc:
                        return self._json(HTTPStatus.UNPROCESSABLE_ENTITY, {"error": "invalid_connector_periodic", "message": str(exc)[:300]})
                if route.path == "/v1/connectors/periodic/sync":
                    service = outer._connector_periodic_service()
                    if service is None:
                        return self._json(HTTPStatus.SERVICE_UNAVAILABLE, {"error": "connector_periodic_unavailable"})
                    payload = self._body()
                    if payload is None:
                        return
                    from .connector_periodic import ConnectorPeriodicError
                    try:
                        return self._json(HTTPStatus.OK, service.sync(str((payload or {}).get("kind") or "")))
                    except (ValueError, ConnectorPeriodicError) as exc:
                        return self._json(HTTPStatus.UNPROCESSABLE_ENTITY, {"error": "invalid_connector_periodic", "message": str(exc)[:300]})
                if route.path == "/v1/connectors/live/settings":
                    service = outer._connector_live_service()
                    if service is None:
                        return self._json(HTTPStatus.SERVICE_UNAVAILABLE, {"error": "connector_live_unavailable"})
                    payload = self._body()
                    if payload is None:
                        return
                    from .connector_live import ConnectorLiveError
                    try:
                        if "periodic" in payload:
                            service.set_periodic(bool(payload.get("periodic")))
                        return self._json(HTTPStatus.OK, service.configure_targets(payload))
                    except (ValueError, ConnectorLiveError) as exc:
                        return self._json(HTTPStatus.UNPROCESSABLE_ENTITY, {"error": "invalid_connector_live", "message": str(exc)[:300]})
                if route.path == "/v1/connectors/live/disconnect":
                    service = outer._connector_live_service()
                    if service is None:
                        return self._json(HTTPStatus.SERVICE_UNAVAILABLE, {"error": "connector_live_unavailable"})
                    payload = self._body()
                    if payload is None:
                        return
                    from .connector_live import ConnectorLiveError
                    try:
                        return self._json(HTTPStatus.OK, service.disconnect(str(payload.get("kind") or "")))
                    except (ValueError, ConnectorLiveError) as exc:
                        return self._json(HTTPStatus.UNPROCESSABLE_ENTITY, {"error": "invalid_connector_live", "message": str(exc)[:300]})
                if route.path == "/v1/channels/telegram/inbound":
                    service = outer._telegram_channel_service()
                    if service is None:
                        return self._json(HTTPStatus.SERVICE_UNAVAILABLE, {"error": "telegram_channel_unavailable"})
                    payload = self._body()
                    if payload is None:
                        return
                    if not isinstance(payload, dict):
                        return self._json(HTTPStatus.UNPROCESSABLE_ENTITY, {"error": "invalid_telegram_channel"})
                    from .telegram_channel import TelegramChannelError
                    try:
                        return self._json(HTTPStatus.OK, service.handle_inbound(payload))
                    except (ValueError, TelegramChannelError) as exc:
                        return self._json(HTTPStatus.UNPROCESSABLE_ENTITY, {"error": "invalid_telegram_channel", "message": str(exc)[:300]})
                if route.path == "/v1/webchat/message":
                    service = outer._webchat_webhook_service()
                    if service is None:
                        return self._json(HTTPStatus.SERVICE_UNAVAILABLE, {"error": "webchat_unavailable"})
                    payload = self._body()
                    if payload is None:
                        return
                    if not isinstance(payload, dict):
                        return self._json(HTTPStatus.UNPROCESSABLE_ENTITY, {"error": "invalid_webchat_message"})
                    from .webchat_webhook import WebchatWebhookError
                    try:
                        return self._json(
                            HTTPStatus.OK,
                            service.handle_webchat_message(
                                payload.get("text", ""),
                                session_id=str(payload.get("session_id") or "default"),
                            ),
                        )
                    except (ValueError, WebchatWebhookError) as exc:
                        return self._json(HTTPStatus.UNPROCESSABLE_ENTITY, {"error": "invalid_webchat_message", "message": str(exc)[:300]})
                if route.path == "/v1/webhook/inbound":
                    service = outer._webchat_webhook_service()
                    if service is None:
                        return self._json(HTTPStatus.SERVICE_UNAVAILABLE, {"error": "webhook_unavailable"})
                    payload = self._body()
                    if payload is None:
                        return
                    if not isinstance(payload, dict):
                        return self._json(HTTPStatus.UNPROCESSABLE_ENTITY, {"error": "invalid_webhook_payload"})
                    from .webchat_webhook import WebchatWebhookError
                    provided = self.headers.get("X-Webhook-Token") or payload.get("webhook_token") or outer._token
                    try:
                        return self._json(
                            HTTPStatus.OK,
                            service.handle_webhook(
                                payload,
                                provided_token=str(provided),
                                expected_token=outer._token,
                            ),
                        )
                    except (ValueError, WebchatWebhookError) as exc:
                        return self._json(HTTPStatus.UNPROCESSABLE_ENTITY, {"error": "invalid_webhook", "message": str(exc)[:300]})
                if route.path == "/v1/channels/sessions":
                    service = outer._channel_sessions_service()
                    if service is None:
                        return self._json(HTTPStatus.SERVICE_UNAVAILABLE, {"error": "channel_sessions_unavailable"})
                    payload = self._body()
                    if payload is None:
                        return
                    if not isinstance(payload, dict):
                        return self._json(HTTPStatus.UNPROCESSABLE_ENTITY, {"error": "invalid_channel_session"})
                    from .channel_sessions import ChannelSessionError
                    try:
                        created = service.create_session(
                            payload.get("profile_id", ""),
                            payload.get("channel", ""),
                            external_thread_id=payload.get("external_thread_id", ""),
                            title=payload.get("title", ""),
                        )
                        return self._json(HTTPStatus.CREATED, created)
                    except (ValueError, ChannelSessionError) as exc:
                        return self._json(HTTPStatus.UNPROCESSABLE_ENTITY, {"error": "invalid_channel_session", "message": str(exc)[:300]})
                if route.path == "/v1/channels/sessions/message":
                    service = outer._channel_sessions_service()
                    if service is None:
                        return self._json(HTTPStatus.SERVICE_UNAVAILABLE, {"error": "channel_sessions_unavailable"})
                    payload = self._body()
                    if payload is None:
                        return
                    if not isinstance(payload, dict):
                        return self._json(HTTPStatus.UNPROCESSABLE_ENTITY, {"error": "invalid_channel_session"})
                    from .channel_sessions import ChannelSessionError
                    try:
                        msg = service.append_message(
                            payload.get("session_id", ""),
                            payload.get("profile_id", ""),
                            payload.get("channel", ""),
                            payload.get("role", ""),
                            payload.get("content", ""),
                        )
                        return self._json(HTTPStatus.CREATED, msg)
                    except (ValueError, ChannelSessionError) as exc:
                        return self._json(HTTPStatus.UNPROCESSABLE_ENTITY, {"error": "invalid_channel_session", "message": str(exc)[:300]})
                if route.path == "/v1/channels/whatsapp/configure":
                    service = outer._whatsapp_channel_service()
                    if service is None:
                        return self._json(HTTPStatus.SERVICE_UNAVAILABLE, {"error": "whatsapp_unavailable"})
                    payload = self._body()
                    if payload is None:
                        return
                    if not isinstance(payload, dict):
                        return self._json(HTTPStatus.UNPROCESSABLE_ENTITY, {"error": "invalid_whatsapp_channel"})
                    from .whatsapp_channel import WhatsAppChannelError
                    try:
                        return self._json(
                            HTTPStatus.OK,
                            service.configure(
                                mode=payload.get("mode", "official_api"),
                                owner_phone=payload.get("owner_phone", ""),
                                enabled=payload.get("enabled", True),
                                owner_autonomy_enabled=payload.get("owner_autonomy_enabled", False),
                                phone_number_id=payload.get("phone_number_id", ""),
                                api_url=payload.get("api_url", ""),
                                baileys_bridge_url=payload.get("baileys_bridge_url", ""),
                            ),
                        )
                    except (ValueError, WhatsAppChannelError) as exc:
                        return self._json(HTTPStatus.UNPROCESSABLE_ENTITY, {"error": "invalid_whatsapp_channel", "message": str(exc)[:300]})
                if route.path == "/v1/channels/whatsapp/inbound":
                    service = outer._whatsapp_channel_service()
                    if service is None:
                        return self._json(HTTPStatus.SERVICE_UNAVAILABLE, {"error": "whatsapp_unavailable"})
                    payload = self._body()
                    if payload is None:
                        return
                    if not isinstance(payload, dict):
                        return self._json(HTTPStatus.UNPROCESSABLE_ENTITY, {"error": "invalid_whatsapp_channel"})
                    from .whatsapp_channel import WhatsAppChannelError
                    try:
                        return self._json(HTTPStatus.OK, service.handle_inbound(payload))
                    except (ValueError, WhatsAppChannelError) as exc:
                        return self._json(HTTPStatus.UNPROCESSABLE_ENTITY, {"error": "invalid_whatsapp_channel", "message": str(exc)[:300]})
                for cname in ("discord", "slack", "signal", "matrix", "teams"):
                    if route.path == f"/v1/channels/{cname}/configure":
                        service = outer._owner_channel_service(cname)
                        if service is None:
                            return self._json(HTTPStatus.SERVICE_UNAVAILABLE, {"error": f"{cname}_unavailable"})
                        payload = self._body()
                        if payload is None:
                            return
                        if not isinstance(payload, dict):
                            return self._json(HTTPStatus.UNPROCESSABLE_ENTITY, {"error": f"invalid_{cname}_channel"})
                        from .messaging_channel import MessagingChannelError
                        try:
                            return self._json(HTTPStatus.OK, service.configure_payload(payload))
                        except (ValueError, MessagingChannelError) as exc:
                            return self._json(HTTPStatus.UNPROCESSABLE_ENTITY, {"error": f"invalid_{cname}_channel", "message": str(exc)[:300]})
                    if route.path == f"/v1/channels/{cname}/inbound":
                        service = outer._owner_channel_service(cname)
                        if service is None:
                            return self._json(HTTPStatus.SERVICE_UNAVAILABLE, {"error": f"{cname}_unavailable"})
                        payload = self._body()
                        if payload is None:
                            return
                        if not isinstance(payload, dict):
                            return self._json(HTTPStatus.UNPROCESSABLE_ENTITY, {"error": f"invalid_{cname}_channel"})
                        from .messaging_channel import MessagingChannelError
                        try:
                            return self._json(HTTPStatus.OK, service.handle_inbound(payload))
                        except (ValueError, MessagingChannelError) as exc:
                            return self._json(HTTPStatus.UNPROCESSABLE_ENTITY, {"error": f"invalid_{cname}_channel", "message": str(exc)[:300]})
                if route.path == "/v1/agents/orchestrator/propose":
                    service = outer._tool_orchestrator_service()
                    if service is None:
                        return self._json(HTTPStatus.SERVICE_UNAVAILABLE, {"error": "orchestrator_unavailable"})
                    payload = self._body()
                    if payload is None:
                        return
                    if not isinstance(payload, dict):
                        return self._json(HTTPStatus.UNPROCESSABLE_ENTITY, {"error": "invalid_orchestrator"})
                    from .tool_orchestrator import ToolOrchestratorError
                    try:
                        return self._json(
                            HTTPStatus.OK,
                            service.propose_call(
                                payload.get("session_id", ""),
                                payload.get("tool_name", ""),
                                payload.get("arguments"),
                                rationale=str(payload.get("rationale") or ""),
                                origin=str(payload.get("origin") or "user"),
                            ),
                        )
                    except (ValueError, ToolOrchestratorError) as exc:
                        return self._json(HTTPStatus.UNPROCESSABLE_ENTITY, {"error": "invalid_orchestrator", "message": str(exc)[:300]})
                if route.path == "/v1/agents/orchestrator/confirm":
                    service = outer._tool_orchestrator_service()
                    if service is None:
                        return self._json(HTTPStatus.SERVICE_UNAVAILABLE, {"error": "orchestrator_unavailable"})
                    payload = self._body()
                    if payload is None:
                        return
                    if not isinstance(payload, dict):
                        return self._json(HTTPStatus.UNPROCESSABLE_ENTITY, {"error": "invalid_orchestrator"})
                    from .tool_orchestrator import ToolOrchestratorError
                    try:
                        return self._json(
                            HTTPStatus.OK,
                            service.confirm_call(
                                payload.get("session_id", ""),
                                payload.get("request_id", ""),
                                payload.get("payload_hash", ""),
                                executor=outer._orchestrator_executor,
                            ),
                        )
                    except (ValueError, ToolOrchestratorError) as exc:
                        return self._json(HTTPStatus.UNPROCESSABLE_ENTITY, {"error": "invalid_orchestrator", "message": str(exc)[:300]})
                if route.path == "/v1/agents/react/step":
                    payload = self._body()
                    if payload is None:
                        return
                    if not isinstance(payload, dict):
                        return self._json(HTTPStatus.UNPROCESSABLE_ENTITY, {"error": "invalid_react_step"})
                    from .react_codeact import ReactCodeActError
                    loop = outer._react_service()
                    try:
                        if "request_id" in payload:
                            return self._json(
                                HTTPStatus.OK,
                                loop.confirm_step(payload.get("request_id", ""), payload.get("payload_hash", "")),
                            )
                        return self._json(
                            HTTPStatus.OK,
                            loop.propose_step(payload.get("thought", ""), payload.get("action")),
                        )
                    except (ValueError, ReactCodeActError) as exc:
                        return self._json(HTTPStatus.UNPROCESSABLE_ENTITY, {"error": "invalid_react_step", "message": str(exc)[:300]})
                if route.path == "/v1/agents/codeact/preview":
                    service = outer._codeact_service()
                    if service is None:
                        return self._json(HTTPStatus.SERVICE_UNAVAILABLE, {"error": "codeact_unavailable"})
                    payload = self._body()
                    if payload is None:
                        return
                    if not isinstance(payload, dict):
                        return self._json(HTTPStatus.UNPROCESSABLE_ENTITY, {"error": "invalid_codeact"})
                    from .react_codeact import ReactCodeActError
                    try:
                        return self._json(
                            HTTPStatus.OK,
                            service.prepare_code(
                                payload.get("code", ""),
                                purpose=str(payload.get("purpose") or ""),
                                timeout_seconds=payload.get("timeout_seconds", 60),
                            ),
                        )
                    except (ValueError, ReactCodeActError) as exc:
                        return self._json(HTTPStatus.UNPROCESSABLE_ENTITY, {"error": "invalid_codeact", "message": str(exc)[:300]})
                if route.path == "/v1/agents/codeact/confirm":
                    service = outer._codeact_service()
                    if service is None:
                        return self._json(HTTPStatus.SERVICE_UNAVAILABLE, {"error": "codeact_unavailable"})
                    payload = self._body()
                    if payload is None:
                        return
                    if not isinstance(payload, dict):
                        return self._json(HTTPStatus.UNPROCESSABLE_ENTITY, {"error": "invalid_codeact"})
                    from .react_codeact import ReactCodeActError
                    try:
                        return self._json(
                            HTTPStatus.OK,
                            service.confirm_run(
                                payload.get("request_id", ""),
                                payload.get("payload_hash", ""),
                            ),
                        )
                    except (ValueError, ReactCodeActError) as exc:
                        return self._json(HTTPStatus.UNPROCESSABLE_ENTITY, {"error": "invalid_codeact", "message": str(exc)[:300]})
                if route.path == "/v1/agents/operators/run":
                    payload = self._body()
                    if payload is None:
                        return
                    if not isinstance(payload, dict):
                        return self._json(HTTPStatus.UNPROCESSABLE_ENTITY, {"error": "invalid_operator"})
                    from .scheduled_operators import OperatorError, run_operator_proposal
                    try:
                        return self._json(
                            HTTPStatus.OK,
                            run_operator_proposal(
                                payload.get("operator_id", ""),
                                context=payload.get("context"),
                            ),
                        )
                    except (ValueError, OperatorError) as exc:
                        return self._json(HTTPStatus.UNPROCESSABLE_ENTITY, {"error": "invalid_operator", "message": str(exc)[:300]})
                if route.path == "/v1/agents/operators/parse-toml":
                    payload = self._body()
                    if payload is None:
                        return
                    if not isinstance(payload, dict):
                        return self._json(HTTPStatus.UNPROCESSABLE_ENTITY, {"error": "invalid_operator_toml"})
                    from .scheduled_operators import OperatorError, parse_operator_toml
                    try:
                        return self._json(HTTPStatus.OK, parse_operator_toml(payload.get("toml", "")))
                    except (ValueError, OperatorError) as exc:
                        return self._json(HTTPStatus.UNPROCESSABLE_ENTITY, {"error": "invalid_operator_toml", "message": str(exc)[:300]})
                if route.path == "/v1/workflows/dag/preview":
                    service = outer._dag_workflow_service()
                    if service is None:
                        return self._json(HTTPStatus.SERVICE_UNAVAILABLE, {"error": "dag_unavailable"})
                    payload = self._body()
                    if payload is None:
                        return
                    if not isinstance(payload, dict):
                        return self._json(HTTPStatus.UNPROCESSABLE_ENTITY, {"error": "invalid_dag"})
                    from .dag_workflows import DagWorkflowError
                    try:
                        return self._json(
                            HTTPStatus.OK,
                            service.prepare_graph(
                                payload.get("name", ""),
                                payload.get("nodes"),
                                payload.get("edges", []),
                            ),
                        )
                    except (ValueError, DagWorkflowError) as exc:
                        return self._json(HTTPStatus.UNPROCESSABLE_ENTITY, {"error": "invalid_dag", "message": str(exc)[:300]})
                if route.path == "/v1/workflows/dag/confirm":
                    service = outer._dag_workflow_service()
                    if service is None:
                        return self._json(HTTPStatus.SERVICE_UNAVAILABLE, {"error": "dag_unavailable"})
                    payload = self._body()
                    if payload is None:
                        return
                    if not isinstance(payload, dict):
                        return self._json(HTTPStatus.UNPROCESSABLE_ENTITY, {"error": "invalid_dag"})
                    from .dag_workflows import DagWorkflowError
                    try:
                        return self._json(
                            HTTPStatus.OK,
                            service.confirm_and_run(
                                payload.get("request_id", ""),
                                payload.get("payload_hash", ""),
                            ),
                        )
                    except (ValueError, DagWorkflowError) as exc:
                        return self._json(HTTPStatus.UNPROCESSABLE_ENTITY, {"error": "invalid_dag", "message": str(exc)[:300]})
                if route.path == "/v1/agents/hybrid/preview":
                    payload = self._body()
                    if payload is None:
                        return
                    if not isinstance(payload, dict):
                        return self._json(HTTPStatus.UNPROCESSABLE_ENTITY, {"error": "invalid_hybrid_agent"})
                    from .hybrid_agents import HybridAgentError
                    try:
                        return self._json(
                            HTTPStatus.OK,
                            outer._hybrid_agents_service().prepare_cloud_assist(
                                payload.get("local_draft", ""),
                                question=payload.get("question", ""),
                                cloud_profile_id=payload.get("cloud_profile_id", ""),
                            ),
                        )
                    except (ValueError, HybridAgentError) as exc:
                        return self._json(HTTPStatus.UNPROCESSABLE_ENTITY, {"error": "invalid_hybrid_agent", "message": str(exc)[:300]})
                if route.path == "/v1/agents/hybrid/confirm":
                    payload = self._body()
                    if payload is None:
                        return
                    if not isinstance(payload, dict):
                        return self._json(HTTPStatus.UNPROCESSABLE_ENTITY, {"error": "invalid_hybrid_agent"})
                    from .hybrid_agents import HybridAgentError
                    try:
                        return self._json(
                            HTTPStatus.OK,
                            outer._hybrid_agents_service().confirm_cloud_assist(
                                payload.get("request_id", ""),
                                payload.get("payload_hash", ""),
                            ),
                        )
                    except (ValueError, HybridAgentError) as exc:
                        return self._json(HTTPStatus.UNPROCESSABLE_ENTITY, {"error": "invalid_hybrid_agent", "message": str(exc)[:300]})
                if route.path == "/v1/agents/code-bridge/preview":
                    service = outer._code_bridge_service()
                    if service is None:
                        return self._json(HTTPStatus.SERVICE_UNAVAILABLE, {"error": "code_bridge_unavailable"})
                    payload = self._body()
                    if payload is None:
                        return
                    if not isinstance(payload, dict):
                        return self._json(HTTPStatus.UNPROCESSABLE_ENTITY, {"error": "invalid_code_bridge"})
                    from .code_agent_bridge import CodeAgentBridgeError
                    try:
                        return self._json(
                            HTTPStatus.OK,
                            service.prepare_delegation(
                                payload.get("provider", ""),
                                payload.get("isolated_repo_dir", ""),
                                payload.get("task_prompt", ""),
                                timeout_seconds=payload.get("timeout_seconds", 300),
                            ),
                        )
                    except (ValueError, CodeAgentBridgeError) as exc:
                        return self._json(HTTPStatus.UNPROCESSABLE_ENTITY, {"error": "invalid_code_bridge", "message": str(exc)[:300]})
                if route.path == "/v1/agents/code-bridge/confirm":
                    service = outer._code_bridge_service()
                    if service is None:
                        return self._json(HTTPStatus.SERVICE_UNAVAILABLE, {"error": "code_bridge_unavailable"})
                    payload = self._body()
                    if payload is None:
                        return
                    if not isinstance(payload, dict):
                        return self._json(HTTPStatus.UNPROCESSABLE_ENTITY, {"error": "invalid_code_bridge"})
                    from .code_agent_bridge import CodeAgentBridgeError
                    try:
                        return self._json(
                            HTTPStatus.OK,
                            service.confirm_delegation(
                                payload.get("request_id", ""),
                                payload.get("payload_hash", ""),
                            ),
                        )
                    except (ValueError, CodeAgentBridgeError) as exc:
                        return self._json(HTTPStatus.UNPROCESSABLE_ENTITY, {"error": "invalid_code_bridge", "message": str(exc)[:300]})
                if route.path == "/v1/a2a/tasks":
                    payload = self._body()
                    if payload is None:
                        return
                    if not isinstance(payload, dict):
                        return self._json(HTTPStatus.UNPROCESSABLE_ENTITY, {"error": "invalid_a2a_task"})
                    from .a2a_protocol import A2AProtocolError, handle_a2a_task
                    auth_hdr = self.headers.get("Authorization", "")
                    provided = auth_hdr.removeprefix("Bearer ").strip()
                    try:
                        return self._json(
                            HTTPStatus.OK,
                            handle_a2a_task(payload, provided_token=provided, expected_token=outer._token),
                        )
                    except (ValueError, A2AProtocolError) as exc:
                        return self._json(HTTPStatus.UNPROCESSABLE_ENTITY, {"error": "invalid_a2a_task", "message": str(exc)[:300]})
                if route.path == "/v1/skills/catalog/register":
                    service = outer._skills_catalog_service()
                    if service is None:
                        return self._json(HTTPStatus.SERVICE_UNAVAILABLE, {"error": "skills_catalog_unavailable"})
                    payload = self._body()
                    if payload is None:
                        return
                    if not isinstance(payload, dict):
                        return self._json(HTTPStatus.UNPROCESSABLE_ENTITY, {"error": "invalid_skill"})
                    from .skills_catalog import SkillsCatalogError
                    pid = str(payload.get("project_id") or (outer._projects.active().id if outer._projects is not None else "default"))
                    try:
                        return self._json(HTTPStatus.CREATED, service.register_agentskill(pid, payload.get("markdown", "")))
                    except (ValueError, SkillsCatalogError) as exc:
                        return self._json(HTTPStatus.UNPROCESSABLE_ENTITY, {"error": "invalid_skill", "message": str(exc)[:300]})
                if route.path == "/v1/skills/import/prepare":
                    service = outer._skills_catalog_service()
                    if service is None:
                        return self._json(HTTPStatus.SERVICE_UNAVAILABLE, {"error": "skills_catalog_unavailable"})
                    payload = self._body()
                    if payload is None:
                        return
                    if not isinstance(payload, dict):
                        return self._json(HTTPStatus.UNPROCESSABLE_ENTITY, {"error": "invalid_skill_import"})
                    from .skills_catalog import SkillsCatalogError
                    pid = str(payload.get("project_id") or (outer._projects.active().id if outer._projects is not None else "default"))
                    try:
                        return self._json(
                            HTTPStatus.OK,
                            service.prepare_import(
                                pid,
                                source=payload.get("source", ""),
                                name=payload.get("name", ""),
                                url=payload.get("url"),
                                files=payload.get("files"),
                            ),
                        )
                    except (ValueError, SkillsCatalogError) as exc:
                        return self._json(HTTPStatus.UNPROCESSABLE_ENTITY, {"error": "invalid_skill_import", "message": str(exc)[:300]})
                if route.path == "/v1/skills/import/confirm":
                    service = outer._skills_catalog_service()
                    if service is None:
                        return self._json(HTTPStatus.SERVICE_UNAVAILABLE, {"error": "skills_catalog_unavailable"})
                    payload = self._body()
                    if payload is None:
                        return
                    if not isinstance(payload, dict):
                        return self._json(HTTPStatus.UNPROCESSABLE_ENTITY, {"error": "invalid_skill_import"})
                    from .skills_catalog import SkillsCatalogError
                    pid = str(payload.get("project_id") or (outer._projects.active().id if outer._projects is not None else "default"))
                    try:
                        return self._json(
                            HTTPStatus.OK,
                            service.confirm_import(
                                pid,
                                payload.get("confirmation_token", ""),
                                bundle_sha256=payload.get("bundle_sha256", ""),
                            ),
                        )
                    except (ValueError, SkillsCatalogError) as exc:
                        return self._json(HTTPStatus.UNPROCESSABLE_ENTITY, {"error": "invalid_skill_import", "message": str(exc)[:300]})
                if route.path == "/v1/skills/manifest/verify":
                    payload = self._body()
                    if payload is None:
                        return
                    if not isinstance(payload, dict):
                        return self._json(HTTPStatus.UNPROCESSABLE_ENTITY, {"error": "invalid_manifest"})
                    from .skills_catalog import SkillsCatalogError, verify_manifest_signature
                    try:
                        return self._json(
                            HTTPStatus.OK,
                            verify_manifest_signature(
                                payload.get("manifest"),
                                payload.get("public_key_hex", ""),
                                payload.get("signature_hex", ""),
                                kind=payload.get("kind", "skill"),
                            ),
                        )
                    except (ValueError, SkillsCatalogError) as exc:
                        return self._json(HTTPStatus.UNPROCESSABLE_ENTITY, {"error": "invalid_manifest", "message": str(exc)[:300]})
                if route.path == "/v1/skills/benchmarks":
                    service = outer._skills_catalog_service()
                    if service is None:
                        return self._json(HTTPStatus.SERVICE_UNAVAILABLE, {"error": "skills_catalog_unavailable"})
                    payload = self._body()
                    if payload is None:
                        return
                    if not isinstance(payload, dict):
                        return self._json(HTTPStatus.UNPROCESSABLE_ENTITY, {"error": "invalid_benchmark"})
                    from .skills_catalog import SkillsCatalogError
                    pid = str(payload.get("project_id") or (outer._projects.active().id if outer._projects is not None else "default"))
                    try:
                        return self._json(
                            HTTPStatus.CREATED,
                            service.record_benchmark(
                                pid,
                                payload.get("skill_name", ""),
                                payload.get("cases", []),
                            ),
                        )
                    except (ValueError, SkillsCatalogError) as exc:
                        return self._json(HTTPStatus.UNPROCESSABLE_ENTITY, {"error": "invalid_benchmark", "message": str(exc)[:300]})
                if route.path == "/v1/tools/http/request":
                    payload = self._body()
                    if payload is None:
                        return
                    if not isinstance(payload, dict):
                        return self._json(HTTPStatus.UNPROCESSABLE_ENTITY, {"error": "invalid_http_request"})
                    from .http_sql_tools import HttpSqlToolError, http_readonly_request
                    try:
                        return self._json(
                            HTTPStatus.OK,
                            http_readonly_request(
                                payload.get("url", ""),
                                method=payload.get("method", "GET"),
                                headers=payload.get("headers"),
                                timeout_s=payload.get("timeout_s", 10.0),
                            ),
                        )
                    except (ValueError, HttpSqlToolError) as exc:
                        return self._json(HTTPStatus.UNPROCESSABLE_ENTITY, {"error": "invalid_http_request", "message": str(exc)[:300]})
                if route.path == "/v1/tools/http/prepare":
                    payload = self._body()
                    if payload is None:
                        return
                    if not isinstance(payload, dict):
                        return self._json(HTTPStatus.UNPROCESSABLE_ENTITY, {"error": "invalid_http_request"})
                    from .http_sql_tools import HttpSqlToolError
                    pid = str(payload.get("project_id") or (outer._projects.active().id if outer._projects is not None else "default"))
                    service = outer._http_sql_tools_service()
                    try:
                        return self._json(
                            HTTPStatus.OK,
                            service.prepare_http_mutation(
                                pid,
                                url=payload.get("url", ""),
                                method=payload.get("method", ""),
                                headers=payload.get("headers"),
                                body=payload.get("body", ""),
                                timeout_s=payload.get("timeout_s", 10.0),
                            ),
                        )
                    except (ValueError, HttpSqlToolError) as exc:
                        return self._json(HTTPStatus.UNPROCESSABLE_ENTITY, {"error": "invalid_http_request", "message": str(exc)[:300]})
                if route.path == "/v1/tools/http/confirm":
                    payload = self._body()
                    if payload is None:
                        return
                    if not isinstance(payload, dict):
                        return self._json(HTTPStatus.UNPROCESSABLE_ENTITY, {"error": "invalid_http_request"})
                    from .http_sql_tools import HttpSqlToolError
                    pid = str(payload.get("project_id") or (outer._projects.active().id if outer._projects is not None else "default"))
                    service = outer._http_sql_tools_service()
                    try:
                        return self._json(
                            HTTPStatus.OK,
                            service.confirm_http_mutation(pid, payload.get("confirmation_token", "")),
                        )
                    except (ValueError, HttpSqlToolError) as exc:
                        return self._json(HTTPStatus.UNPROCESSABLE_ENTITY, {"error": "invalid_http_request", "message": str(exc)[:300]})
                if route.path == "/v1/tools/sql/query":
                    payload = self._body()
                    if payload is None:
                        return
                    if not isinstance(payload, dict):
                        return self._json(HTTPStatus.UNPROCESSABLE_ENTITY, {"error": "invalid_sql_query"})
                    from .http_sql_tools import HttpSqlToolError, query_postgres, query_sqlite
                    engine = str(payload.get("engine") or "sqlite").strip().lower()
                    sql = payload.get("sql", "")
                    max_rows = payload.get("max_rows", 50)
                    try:
                        if engine == "sqlite":
                            if outer._backups is None:
                                return self._json(HTTPStatus.SERVICE_UNAVAILABLE, {"error": "sqlite_unavailable"})
                            rel = str(payload.get("db_path") or "memory.sqlite3")
                            root = outer._backups.data_dir.resolve()
                            target = (root / rel).resolve()
                            if not target.is_relative_to(root):
                                raise HttpSqlToolError("Banco SQLite fora do workspace ativo.")
                            return self._json(HTTPStatus.OK, query_sqlite(target, sql, max_rows=max_rows))
                        if engine in {"postgresql", "postgres"}:
                            return self._json(HTTPStatus.OK, query_postgres(payload.get("dsn", ""), sql, max_rows=max_rows))
                        raise HttpSqlToolError("Motor SQL inválido; use sqlite ou postgresql.")
                    except (ValueError, HttpSqlToolError) as exc:
                        return self._json(HTTPStatus.UNPROCESSABLE_ENTITY, {"error": "invalid_sql_query", "message": str(exc)[:300]})
                if route.path == "/v1/tools/workspace/inspect":
                    if outer._backups is None:
                        return self._json(HTTPStatus.SERVICE_UNAVAILABLE, {"error": "workspace_unavailable"})
                    payload = self._body()
                    if payload is None:
                        return
                    if not isinstance(payload, dict):
                        return self._json(HTTPStatus.UNPROCESSABLE_ENTITY, {"error": "invalid_workspace_inspect"})
                    from .git_patch_tool import GitPatchToolError, inspect_workspace
                    try:
                        return self._json(
                            HTTPStatus.OK,
                            inspect_workspace(
                                outer._backups.data_dir,
                                payload.get("action", "read_file"),
                                rel_path=payload.get("path"),
                                max_lines=payload.get("max_lines", 200),
                            ),
                        )
                    except (ValueError, GitPatchToolError) as exc:
                        return self._json(HTTPStatus.UNPROCESSABLE_ENTITY, {"error": "invalid_workspace_inspect", "message": str(exc)[:300]})
                if route.path == "/v1/tools/workspace/patch/prepare":
                    if outer._backups is None:
                        return self._json(HTTPStatus.SERVICE_UNAVAILABLE, {"error": "workspace_unavailable"})
                    payload = self._body()
                    if payload is None:
                        return
                    if not isinstance(payload, dict):
                        return self._json(HTTPStatus.UNPROCESSABLE_ENTITY, {"error": "invalid_workspace_patch"})
                    from .git_patch_tool import GitPatchToolError
                    pid = str(payload.get("project_id") or (outer._projects.active().id if outer._projects is not None else "default"))
                    service = outer._git_patch_tool_service()
                    try:
                        return self._json(
                            HTTPStatus.OK,
                            service.prepare_patch(
                                pid,
                                outer._backups.data_dir,
                                payload.get("path", ""),
                                payload.get("new_content", ""),
                                developer_mode=bool(payload.get("developer_mode", False)),
                            ),
                        )
                    except (ValueError, GitPatchToolError) as exc:
                        return self._json(HTTPStatus.UNPROCESSABLE_ENTITY, {"error": "invalid_workspace_patch", "message": str(exc)[:300]})
                if route.path == "/v1/tools/workspace/patch/confirm":
                    payload = self._body()
                    if payload is None:
                        return
                    if not isinstance(payload, dict):
                        return self._json(HTTPStatus.UNPROCESSABLE_ENTITY, {"error": "invalid_workspace_patch"})
                    from .git_patch_tool import GitPatchToolError
                    pid = str(payload.get("project_id") or (outer._projects.active().id if outer._projects is not None else "default"))
                    service = outer._git_patch_tool_service()
                    try:
                        return self._json(
                            HTTPStatus.OK,
                            service.confirm_patch(
                                pid,
                                payload.get("confirmation_token", ""),
                                expected_diff_sha256=payload.get("diff_sha256", ""),
                            ),
                        )
                    except (ValueError, GitPatchToolError) as exc:
                        return self._json(HTTPStatus.UNPROCESSABLE_ENTITY, {"error": "invalid_workspace_patch", "message": str(exc)[:300]})
                if route.path == "/v1/tools/code/prepare":
                    service = outer._media_code_tools_service()
                    if service is None:
                        return self._json(HTTPStatus.SERVICE_UNAVAILABLE, {"error": "code_tool_unavailable"})
                    payload = self._body()
                    if payload is None:
                        return
                    if not isinstance(payload, dict):
                        return self._json(HTTPStatus.UNPROCESSABLE_ENTITY, {"error": "invalid_code_tool"})
                    from .media_code_tools import MediaCodeToolError
                    pid = str(payload.get("project_id") or (outer._projects.active().id if outer._projects is not None else "default"))
                    try:
                        return self._json(
                            HTTPStatus.OK,
                            service.prepare_code_exec(
                                pid,
                                code=payload.get("code", ""),
                                purpose=payload.get("purpose", ""),
                                timeout_seconds=payload.get("timeout_seconds", 60),
                            ),
                        )
                    except (ValueError, MediaCodeToolError) as exc:
                        return self._json(HTTPStatus.UNPROCESSABLE_ENTITY, {"error": "invalid_code_tool", "message": str(exc)[:300]})
                if route.path == "/v1/tools/code/confirm":
                    service = outer._media_code_tools_service()
                    if service is None:
                        return self._json(HTTPStatus.SERVICE_UNAVAILABLE, {"error": "code_tool_unavailable"})
                    payload = self._body()
                    if payload is None:
                        return
                    if not isinstance(payload, dict):
                        return self._json(HTTPStatus.UNPROCESSABLE_ENTITY, {"error": "invalid_code_tool"})
                    from .media_code_tools import MediaCodeToolError
                    pid = str(payload.get("project_id") or (outer._projects.active().id if outer._projects is not None else "default"))
                    try:
                        return self._json(HTTPStatus.OK, service.confirm_code_exec(pid, payload.get("confirmation_token", "")))
                    except (ValueError, MediaCodeToolError) as exc:
                        return self._json(HTTPStatus.UNPROCESSABLE_ENTITY, {"error": "invalid_code_tool", "message": str(exc)[:300]})
                if route.path == "/v1/tools/image/prepare":
                    service = outer._media_code_tools_service()
                    if service is None:
                        return self._json(HTTPStatus.SERVICE_UNAVAILABLE, {"error": "image_tool_unavailable"})
                    payload = self._body()
                    if payload is None:
                        return
                    if not isinstance(payload, dict):
                        return self._json(HTTPStatus.UNPROCESSABLE_ENTITY, {"error": "invalid_image_tool"})
                    from .media_code_tools import MediaCodeToolError
                    pid = str(payload.get("project_id") or (outer._projects.active().id if outer._projects is not None else "default"))
                    try:
                        return self._json(
                            HTTPStatus.OK,
                            service.prepare_image_generation(
                                pid,
                                prompt=payload.get("prompt", ""),
                                provider=payload.get("provider", "local"),
                                endpoint=payload.get("endpoint", ""),
                                size=payload.get("size", "512x512"),
                            ),
                        )
                    except (ValueError, MediaCodeToolError) as exc:
                        return self._json(HTTPStatus.UNPROCESSABLE_ENTITY, {"error": "invalid_image_tool", "message": str(exc)[:300]})
                if route.path == "/v1/tools/image/confirm":
                    service = outer._media_code_tools_service()
                    if service is None:
                        return self._json(HTTPStatus.SERVICE_UNAVAILABLE, {"error": "image_tool_unavailable"})
                    payload = self._body()
                    if payload is None:
                        return
                    if not isinstance(payload, dict):
                        return self._json(HTTPStatus.UNPROCESSABLE_ENTITY, {"error": "invalid_image_tool"})
                    from .media_code_tools import MediaCodeToolError
                    pid = str(payload.get("project_id") or (outer._projects.active().id if outer._projects is not None else "default"))
                    try:
                        return self._json(HTTPStatus.OK, service.confirm_image_generation(pid, payload.get("confirmation_token", "")))
                    except (ValueError, MediaCodeToolError) as exc:
                        return self._json(HTTPStatus.UNPROCESSABLE_ENTITY, {"error": "invalid_image_tool", "message": str(exc)[:300]})
                if route.path == "/v1/tools/voice/opt-in":
                    service = outer._media_code_tools_service()
                    if service is None:
                        return self._json(HTTPStatus.SERVICE_UNAVAILABLE, {"error": "voice_tool_unavailable"})
                    payload = self._body()
                    if payload is None:
                        return
                    if not isinstance(payload, dict):
                        return self._json(HTTPStatus.UNPROCESSABLE_ENTITY, {"error": "invalid_voice_tool"})
                    from .media_code_tools import MediaCodeToolError
                    pid = str(payload.get("project_id") or (outer._projects.active().id if outer._projects is not None else "default"))
                    try:
                        return self._json(HTTPStatus.OK, service.set_voice_tools_opt_in(pid, bool(payload.get("enabled", False))))
                    except (ValueError, MediaCodeToolError) as exc:
                        return self._json(HTTPStatus.UNPROCESSABLE_ENTITY, {"error": "invalid_voice_tool", "message": str(exc)[:300]})
                if route.path == "/v1/tools/voice/transcribe":
                    service = outer._media_code_tools_service()
                    if service is None:
                        return self._json(HTTPStatus.SERVICE_UNAVAILABLE, {"error": "voice_tool_unavailable"})
                    payload = self._body()
                    if payload is None:
                        return
                    if not isinstance(payload, dict):
                        return self._json(HTTPStatus.UNPROCESSABLE_ENTITY, {"error": "invalid_voice_tool"})
                    from .media_code_tools import MediaCodeToolError
                    pid = str(payload.get("project_id") or (outer._projects.active().id if outer._projects is not None else "default"))
                    try:
                        return self._json(
                            HTTPStatus.OK,
                            service.transcribe_audio_tool(pid, payload.get("path", ""), language=payload.get("language", "pt")),
                        )
                    except (ValueError, MediaCodeToolError) as exc:
                        return self._json(HTTPStatus.UNPROCESSABLE_ENTITY, {"error": "invalid_voice_tool", "message": str(exc)[:300]})
                if route.path == "/v1/tools/voice/speak/prepare":
                    service = outer._media_code_tools_service()
                    if service is None:
                        return self._json(HTTPStatus.SERVICE_UNAVAILABLE, {"error": "voice_tool_unavailable"})
                    payload = self._body()
                    if payload is None:
                        return
                    if not isinstance(payload, dict):
                        return self._json(HTTPStatus.UNPROCESSABLE_ENTITY, {"error": "invalid_voice_tool"})
                    from .media_code_tools import MediaCodeToolError
                    pid = str(payload.get("project_id") or (outer._projects.active().id if outer._projects is not None else "default"))
                    try:
                        return self._json(
                            HTTPStatus.OK,
                            service.prepare_speak_tool(pid, payload.get("text", ""), voice=payload.get("voice", "pt_BR-faber-medium")),
                        )
                    except (ValueError, MediaCodeToolError) as exc:
                        return self._json(HTTPStatus.UNPROCESSABLE_ENTITY, {"error": "invalid_voice_tool", "message": str(exc)[:300]})
                if route.path == "/v1/tools/voice/speak/confirm":
                    service = outer._media_code_tools_service()
                    if service is None:
                        return self._json(HTTPStatus.SERVICE_UNAVAILABLE, {"error": "voice_tool_unavailable"})
                    payload = self._body()
                    if payload is None:
                        return
                    if not isinstance(payload, dict):
                        return self._json(HTTPStatus.UNPROCESSABLE_ENTITY, {"error": "invalid_voice_tool"})
                    from .media_code_tools import MediaCodeToolError
                    pid = str(payload.get("project_id") or (outer._projects.active().id if outer._projects is not None else "default"))
                    try:
                        return self._json(HTTPStatus.OK, service.confirm_speak_tool(pid, payload.get("confirmation_token", "")))
                    except (ValueError, MediaCodeToolError) as exc:
                        return self._json(HTTPStatus.UNPROCESSABLE_ENTITY, {"error": "invalid_voice_tool", "message": str(exc)[:300]})
                if route.path == "/v1/browser/a11y/snapshot":
                    payload = self._body()
                    if payload is None:
                        return
                    if not isinstance(payload, dict):
                        return self._json(HTTPStatus.UNPROCESSABLE_ENTITY, {"error": "invalid_a11y_browser"})
                    from .a11y_browser import A11yBrowserError
                    pid = str(payload.get("project_id") or (outer._projects.active().id if outer._projects is not None else "default"))
                    service = outer._a11y_browser_service()
                    try:
                        return self._json(
                            HTTPStatus.OK,
                            service.snapshot(pid, url=payload.get("url", ""), html=payload.get("html")),
                        )
                    except (ValueError, A11yBrowserError) as exc:
                        return self._json(HTTPStatus.UNPROCESSABLE_ENTITY, {"error": "invalid_a11y_browser", "message": str(exc)[:300]})
                if route.path == "/v1/browser/a11y/action/prepare":
                    payload = self._body()
                    if payload is None:
                        return
                    if not isinstance(payload, dict):
                        return self._json(HTTPStatus.UNPROCESSABLE_ENTITY, {"error": "invalid_a11y_browser"})
                    from .a11y_browser import A11yBrowserError
                    pid = str(payload.get("project_id") or (outer._projects.active().id if outer._projects is not None else "default"))
                    service = outer._a11y_browser_service()
                    try:
                        return self._json(
                            HTTPStatus.OK,
                            service.prepare_action(
                                pid,
                                ref=payload.get("ref", ""),
                                action=payload.get("action", ""),
                                value=payload.get("value", ""),
                            ),
                        )
                    except (ValueError, A11yBrowserError) as exc:
                        return self._json(HTTPStatus.UNPROCESSABLE_ENTITY, {"error": "invalid_a11y_browser", "message": str(exc)[:300]})
                if route.path == "/v1/browser/a11y/action/confirm":
                    payload = self._body()
                    if payload is None:
                        return
                    if not isinstance(payload, dict):
                        return self._json(HTTPStatus.UNPROCESSABLE_ENTITY, {"error": "invalid_a11y_browser"})
                    from .a11y_browser import A11yBrowserError
                    pid = str(payload.get("project_id") or (outer._projects.active().id if outer._projects is not None else "default"))
                    service = outer._a11y_browser_service()
                    try:
                        return self._json(
                            HTTPStatus.OK,
                            service.confirm_action(pid, payload.get("confirmation_token", "")),
                        )
                    except (ValueError, A11yBrowserError) as exc:
                        return self._json(HTTPStatus.UNPROCESSABLE_ENTITY, {"error": "invalid_a11y_browser", "message": str(exc)[:300]})
                if route.path == "/v1/backups/restore": return self._backup_restore()
                if route.path == "/v1/projects":
                    if outer._projects is None:
                        return self._json(HTTPStatus.SERVICE_UNAVAILABLE, {"error": "projects_unavailable"})
                    payload = self._body()
                    name = payload.get("name") if isinstance(payload, dict) else None
                    try:
                        project = outer._projects.create(name)
                    except (ProjectError, TypeError):
                        return self._json(HTTPStatus.UNPROCESSABLE_ENTITY, {"error": "invalid_project"})
                    return self._json(HTTPStatus.CREATED, {"id": project.id, "name": project.name})
                if route.path == "/v1/projects/activate":
                    if outer._ai_providers and outer._ai_providers.busy:
                        return self._json(HTTPStatus.CONFLICT, {"error": "ai_job_in_progress"})
                    if outer._projects is None:
                        return self._json(HTTPStatus.SERVICE_UNAVAILABLE, {"error": "projects_unavailable"})
                    payload = self._body()
                    project_id = payload.get("project_id") if isinstance(payload, dict) else None
                    try:
                        project = outer._projects.activate(project_id)
                    except (ProjectError, TypeError):
                        return self._json(HTTPStatus.UNPROCESSABLE_ENTITY, {"error": "invalid_project"})
                    # Reviews, AI proposals, test runs and approvals never outlive the project they were made in.
                    for spec in REVIEWED:
                        outer._reset_reviewed(spec)
                    if outer._ai_providers is not None:
                        outer._ai_providers.discard()
                    if outer._browser is not None:
                        outer._browser.end()  # cookies and pages never cross projects
                    if outer._skills_catalog is not None:
                        outer._skills_catalog.reset_pending()
                    if outer._http_sql_tools is not None:
                        outer._http_sql_tools.reset_pending()
                    if outer._git_patch_tool is not None:
                        outer._git_patch_tool.reset_pending()
                    if outer._media_code_tools is not None:
                        outer._media_code_tools.reset_pending()
                    if outer._a11y_browser is not None:
                        outer._a11y_browser.reset_pending()
                    for identifier, request in list(outer._note_requests.items()):
                        if request.proposal.capability in {"meetings", "ai_providers", "planner", "browser"}:
                            outer._note_requests.pop(identifier)
                            outer._runtime.cancel_request(request)
                    return self._json(HTTPStatus.OK, {"id": project.id, "name": project.name})
                if route.path == "/v1/backups":
                    if outer._ai_providers and outer._ai_providers.busy:
                        return self._json(HTTPStatus.CONFLICT, {"error": "ai_job_in_progress"})
                    if outer._backups is None:
                        return self._json(HTTPStatus.SERVICE_UNAVAILABLE, {"error": "backups_unavailable"})
                    if outer._apple_health and outer._apple_health.status()["busy"]:
                        return self._json(HTTPStatus.CONFLICT, {"error": "health_job_in_progress"})
                    if outer._mcp and outer._mcp.busy:
                        return self._json(HTTPStatus.CONFLICT, {"error": "mcp_job_in_progress"})
                    if outer._semantic and outer._semantic.busy:
                        return self._json(HTTPStatus.CONFLICT, {"error": "semantic_job_in_progress"})
                    path = outer._backups.create(outer._backups.data_dir / "backups" / f"jarvis3-{datetime.now().strftime('%Y%m%d-%H%M%S')}.zip")
                    return self._json(HTTPStatus.CREATED, {"path": str(path)})
                if route.path == "/v1/note-proposals":
                    return self._create_note_proposal()
                if route.path == "/v1/context-proposals":
                    return self._create_context_proposal()
                if route.path == "/v1/memory/suggestions":
                    return self._suggest_memory_context()
                if route.path == "/v1/facts/candidates":
                    if outer._fact_extractor is None:
                        return self._json(HTTPStatus.SERVICE_UNAVAILABLE, {"error": "fact_extraction_unavailable"})
                    payload = self._body()
                    if payload is None:
                        return
                    raw_limit = payload.get("limit", 100) if isinstance(payload, dict) else 100
                    if isinstance(raw_limit, bool) or not isinstance(raw_limit, int) or not 1 <= raw_limit <= 200:
                        return self._json(HTTPStatus.UNPROCESSABLE_ENTITY, {"error": "invalid_limit"})
                    candidates = outer._fact_extractor.extract_candidates(outer._runtime.recent_messages(raw_limit))
                    return self._json(HTTPStatus.OK, {"candidates": candidates})
                if route.path == "/v1/memory-exclusion-proposals":
                    return self._create_memory_exclusion_proposal()
                if route.path == "/v1/memory/settings":
                    return self._set_memory_retention()
                if route.path.startswith("/v1/memory-exclusion-proposals/") and route.path.endswith("/confirm"):
                    return self._confirm_memory_exclusion(route.path)
                if route.path.startswith("/v1/memory-exclusions/") and route.path.endswith("/restore"):
                    return self._restore_memory_exclusion(route.path)
                if route.path == "/v1/routine-proposals": return self._routine_create()
                if route.path == "/v1/routine-schedules":
                    payload = self._body()
                    if not isinstance(payload, dict): return
                    identifier = payload.get("routine_id")
                    routine = outer._routines.get(identifier) if outer._routines else None
                    if routine is None or not isinstance(payload.get("enabled"), bool):
                        return self._json(HTTPStatus.UNPROCESSABLE_ENTITY, {"error": "invalid_schedule"})
                    state = "Ativar" if payload["enabled"] else "Pausar"
                    return self._routine_request("schedule", payload, f"{state} geração {routine['frequency']} para {routine['title'][:200]}, data {str(payload.get('start_date'))[:20]}. Somente tarefas locais no projeto aberto.")
                if route.path == "/v1/routine-deletions": return self._routine_delete()
                if route.path == "/v1/routine-task-proposals": return self._routine_task()
                if route.path == "/v1/task-proposals":
                    return self._create_task_proposal()
                if route.path == "/v1/task-progress":
                    payload = self._body()
                    if not isinstance(payload, dict) or payload.get("operation") not in {"add", "toggle", "pause", "cancel", "resume", "assign"}:
                        return self._json(HTTPStatus.UNPROCESSABLE_ENTITY, {"error": "invalid_progress"})
                    labels = {"add": "Adicionar etapa", "toggle": "Atualizar etapa", "pause": "Pausar tarefa", "cancel": "Cancelar tarefa", "resume": "Retomar tarefa", "assign": "Definir responsável"}
                    return self._task_request("progress", payload, f"{labels[payload['operation']]}: {str(payload.get('title') or payload.get('task_id'))[:200]}. Confirmar alteração local.")
                if route.path in {"/v1/browser/preview", "/v1/browser/proposals", "/v1/browser/end"}:
                    # Phase 15.10: every step is reviewed; passwords stay in the service's RAM, never in the journal.
                    payload = self._body()
                    if not isinstance(payload, dict) or outer._browser is None:
                        return self._json(HTTPStatus.UNPROCESSABLE_ENTITY, {"error": "browser_unavailable"})
                    try:
                        if route.path.endswith("/end"):
                            for identifier, request in list(outer._note_requests.items()):
                                if request.proposal.capability == "browser":
                                    outer._note_requests.pop(identifier)
                                    outer._runtime.cancel_request(request)
                            return self._json(HTTPStatus.OK, outer._browser.end())
                        if route.path.endswith("/preview"):
                            return self._json(HTTPStatus.OK, outer._browser.prepare(payload.get("action"), payload))
                        parameters = {"request_id": payload.get("request_id"), "payload_hash": payload.get("payload_hash")}
                        summary = outer._browser.summary(parameters)
                        turn = outer._runtime.receive("Passo revisado do navegador")
                        request = outer._runtime.request_approval(turn.id, ActionProposal("browser", "apply", parameters, summary))
                    except (ValueError, TypeError, RuntimeError) as error:
                        return self._json(HTTPStatus.UNPROCESSABLE_ENTITY, {"error": "browser_invalid", "message": str(error)[:300] if isinstance(error, ValueError) else ""})
                    outer._note_requests[request.approval_id] = request
                    return self._json(HTTPStatus.CREATED, self._approval_payload(request))
                if route.path in {"/v1/knowledge-proposals", "/v1/knowledge/remove"}:
                    payload = self._body()
                    if not isinstance(payload, dict) or outer._knowledge is None:
                        return self._json(HTTPStatus.UNPROCESSABLE_ENTITY, {"error": "knowledge_unavailable"})
                    try:
                        if route.path.endswith("/remove"):
                            # Removing a fact you added needs no confirmation.
                            return self._json(HTTPStatus.OK, outer._knowledge.remove(payload.get("fact_id")))
                        if sum(request.proposal.capability == "knowledge" for request in outer._note_requests.values()) >= 10:
                            raise ValueError("Confirme ou descarte as revisões abertas do grafo antes.")
                        match = outer._knowledge.check(payload)
                        parameters = {key: match[key] for key in ("subject", "relation", "object", "note_id", "quote", "note_digest")}
                        turn = outer._runtime.receive("Guardar fato no grafo de conhecimento")
                        request = outer._runtime.request_approval(turn.id, ActionProposal("knowledge", "add", parameters, outer._knowledge.summary(parameters)))
                    except (ValueError, OSError, RuntimeError, TypeError) as error:
                        return self._json(HTTPStatus.UNPROCESSABLE_ENTITY, {"error": "knowledge_invalid", "message": str(error)[:300] if isinstance(error, ValueError) else ""})
                    outer._note_requests[request.approval_id] = request
                    return self._json(HTTPStatus.CREATED, self._approval_payload(request))
                if route.path == "/v1/project-notebook-proposals":
                    payload = self._body()
                    if not isinstance(payload, dict) or payload.get("action") not in {"update", "decision"}:
                        return self._json(HTTPStatus.UNPROCESSABLE_ENTITY, {"error": "invalid_project"})
                    try:
                        turn = outer._runtime.receive("Atualizar caderno do projeto")
                        request = outer._runtime.request_approval(turn.id, ActionProposal("projects", payload["action"], payload, "Salvar as informações revisadas no projeto atual."))
                    except (ValueError, RuntimeError):
                        return self._json(HTTPStatus.UNPROCESSABLE_ENTITY, {"error": "invalid_project"})
                    outer._note_requests[request.approval_id] = request
                    return self._json(HTTPStatus.CREATED, self._approval_payload(request))
                if route.path == "/v1/calendars/background-stop":
                    # Removing a permission needs no confirmation (phase 15.5).
                    payload = self._body()
                    if payload is None: return
                    service = outer._calendars
                    if service is None: return self._json(HTTPStatus.SERVICE_UNAVAILABLE, {"error": "calendars_unavailable"})
                    if payload.get("project_id") != service.project_id: return self._json(HTTPStatus.CONFLICT, {"error": "calendar_project_changed"})
                    if payload.get("provider") not in {"google", "outlook"}: return self._json(HTTPStatus.UNPROCESSABLE_ENTITY, {"error": "invalid_provider"})
                    stopped = service.stop_background(payload["provider"])
                    return self._json(HTTPStatus.OK, {"stopped": stopped, "message": "Sincronização em segundo plano parada." if stopped else "Nada estava armado."})
                if route.path in {"/v1/calendars/preview", "/v1/calendars/proposals", "/v1/calendars/discard", "/v1/calendars/auth-url"}:
                    payload = self._body()
                    if payload is None: return
                    service = outer._calendars
                    if service is None: return self._json(HTTPStatus.SERVICE_UNAVAILABLE, {"error": "calendars_unavailable"})
                    if payload.get("project_id") != service.project_id: return self._json(HTTPStatus.CONFLICT, {"error": "calendar_project_changed"})
                    try:
                        if route.path.endswith("/discard"):
                            service.discard()
                            for identifier, request in list(outer._note_requests.items()):
                                if request.proposal.capability in {"calendar_accounts", "google_calendar", "outlook_calendar"}:
                                    outer._note_requests.pop(identifier)
                                    outer._runtime.cancel_request(request)
                            return self._json(HTTPStatus.OK, {"message": "Calendários cancelados/descartados. Envios já feitos não são desfeitos."})
                        if route.path.endswith("/auth-url"):
                            return self._json(HTTPStatus.OK, service.auth_url(payload.get("provider")))
                        if route.path.endswith("/preview"):
                            return self._json(HTTPStatus.OK, service.prepare(payload.get("provider"), payload.get("action"), payload))
                        parameters = {key: payload.get(key) for key in ("request_id", "payload_hash")}
                        if sum(request.proposal.capability in {"calendar_accounts", "google_calendar", "outlook_calendar"} for request in outer._note_requests.values()) >= 10: raise ValueError("Descarte aprovações anteriores.")
                        summary = service.summary(parameters)
                        turn = outer._runtime.receive("Operação de calendário externo revisada")
                        request = outer._runtime.request_approval(turn.id, ActionProposal(service.capability(parameters), "apply", parameters, summary))
                    except (OSError, ValueError, TypeError, KeyError, RuntimeError, RecursionError, sqlite3.Error):
                        return self._json(HTTPStatus.UNPROCESSABLE_ENTITY, {"error": "invalid_calendar_review", "message": "Revisão indisponível. Confira conta, Client ID desktop, permissões, datas/fuso, limite e validade da consulta. Nenhuma repetição automática."})
                    outer._note_requests[request.approval_id] = request
                    return self._json(HTTPStatus.CREATED, {**self._approval_payload(request), "autonomy": outer._panel_autonomy(request, service)})
                if route.path in {"/v1/nvidia-consent/preview", "/v1/nvidia-consent/confirm", "/v1/ai-providers/standing-chat"}:
                    payload = self._body()
                    if payload is None:
                        return
                    service = outer._ai_providers
                    consent = getattr(service, "consent", None) if service is not None else None
                    if service is None or consent is None:
                        return self._json(HTTPStatus.SERVICE_UNAVAILABLE, {"error": "consent_unavailable"})
                    if payload.get("project_id") != service.project_id:
                        return self._json(HTTPStatus.CONFLICT, {"error": "ai_project_changed"})
                    try:
                        if route.path.endswith("/standing-chat"):
                            return self._json(
                                HTTPStatus.OK,
                                service.standing_chat(payload.get("profile_id", ""), payload.get("text", "")),
                            )
                        if route.path.endswith("/preview"):
                            return self._json(
                                HTTPStatus.OK,
                                consent.prepare(payload.get("scope", ""), payload.get("enabled")),
                            )
                        return self._json(
                            HTTPStatus.OK,
                            consent.confirm(payload.get("request_id", ""), payload.get("payload_hash", "")),
                        )
                    except (OSError, ValueError, TypeError) as exc:
                        return self._json(HTTPStatus.UNPROCESSABLE_ENTITY, {"error": "invalid_consent", "message": str(exc)[:300]})
                if route.path in {"/v1/ai-providers/preview", "/v1/ai-providers/proposals", "/v1/ai-providers/discard", "/v1/ai-providers/cancel", "/v1/ai-providers/suggest-route"}:
                    payload = self._body()
                    if payload is None: return
                    service = outer._ai_providers
                    if service is None: return self._json(HTTPStatus.SERVICE_UNAVAILABLE, {"error": "ai_providers_unavailable"})
                    if payload.get("project_id") != service.project_id: return self._json(HTTPStatus.CONFLICT, {"error": "ai_project_changed"})
                    try:
                        if route.path.endswith("/suggest-route"):
                            from .ai_routing import suggest_route

                            snap = service.snapshot()
                            local_ready = bool(outer._local_ai and getattr(outer._local_ai, "value", {}).get("enabled"))
                            return self._json(
                                HTTPStatus.OK,
                                suggest_route(
                                    payload.get("task_kind", "chat"),
                                    payload.get("text", ""),
                                    snap["profiles"],
                                    local_ai_ready=local_ready,
                                    default_id=snap["default_id"],
                                ),
                            )
                        outer._expire_ai_reviews()
                        if route.path.endswith("/cancel"):
                            identifier = payload.get("job_id")
                            if not isinstance(identifier, str): raise ValueError("Job inválido.")
                            return self._json(HTTPStatus.OK, service.cancel(identifier))
                        if route.path.endswith("/discard"):
                            identifier_to_discard = payload.get("request_id")
                            if identifier_to_discard is not None and not isinstance(identifier_to_discard, str):
                                raise ValueError("Revisão inválida.")
                            service.discard(identifier_to_discard)
                            for identifier, request in list(outer._note_requests.items()):
                                if request.proposal.capability == "ai_providers" and (identifier_to_discard is None or request.proposal.parameters.get("request_id") == identifier_to_discard):
                                    outer._note_requests.pop(identifier)
                                    outer._runtime.cancel_request(request)
                            return self._json(HTTPStatus.OK, {"message": "Revisões de IA descartadas. Operações iniciadas não são desfeitas."})
                        if route.path.endswith("/preview"):
                            return self._json(HTTPStatus.OK, service.prepare(payload.get("action"), payload))
                        if sum(r.proposal.capability == "ai_providers" for r in outer._note_requests.values()) >= 5:
                            raise ValueError("Descarte aprovações anteriores.")
                        parameters = {"request_id": payload.get("request_id"), "payload_hash": payload.get("payload_hash")}
                        summary = service.summary(parameters)
                        turn = outer._runtime.receive("Operação de IA revisada")
                        request = outer._runtime.request_approval(turn.id, ActionProposal("ai_providers", "apply", parameters, summary))
                    except (OSError, ValueError, TypeError, KeyError, RuntimeError, sqlite3.Error):
                        return self._json(HTTPStatus.UNPROCESSABLE_ENTITY, {"error": "invalid_ai_review", "message": "Revisão de IA recusada. Confira campos, destino local/fixo, modelo e validade; nenhuma chave é retornada."})
                    outer._note_requests[request.approval_id] = request
                    return self._json(HTTPStatus.CREATED, self._approval_payload(request))
                if route.path in {"/v1/telegram/preview", "/v1/telegram/proposals", "/v1/telegram/discard", "/v1/telegram/check", "/v1/telegram/auto-stop", "/v1/telegram/messages-clear", "/v1/telegram/group-remove"}:
                    payload = self._body()
                    if payload is None: return
                    service = outer._telegram
                    if service is None: return self._json(HTTPStatus.SERVICE_UNAVAILABLE, {"error": "telegram_unavailable"})
                    if payload.get("project_id") != service.project_id: return self._json(HTTPStatus.CONFLICT, {"error": "telegram_project_changed"})
                    try:
                        if route.path.endswith("/discard"):
                            service.discard()
                            for identifier, request in list(outer._note_requests.items()):
                                if request.proposal.capability == "telegram":
                                    outer._note_requests.pop(identifier)
                                    outer._runtime.cancel_request(request)
                            return self._json(HTTPStatus.OK, {"message": "Revisões de Telegram descartadas. Mensagens já enviadas não são desfeitas."})
                        if route.path.endswith("/auto-stop"):
                            return self._json(HTTPStatus.OK, service.auto_stop())
                        if route.path.endswith("/messages-clear"):
                            return self._json(HTTPStatus.OK, service.clear_messages())
                        if route.path.endswith("/group-remove"):
                            return self._json(HTTPStatus.OK, service.remove_group(payload.get("label")))
                        if route.path.endswith("/check"):
                            return self._json(HTTPStatus.OK, service.check())
                        if route.path.endswith("/preview"):
                            return self._json(HTTPStatus.OK, service.prepare(payload.get("action"), payload))
                        if sum(request.proposal.capability == "telegram" for request in outer._note_requests.values()) >= 5: raise ValueError("Descarte aprovações anteriores.")
                        parameters = {"request_id": payload.get("request_id"), "payload_hash": payload.get("payload_hash")}
                        summary = service.summary(parameters)
                        turn = outer._runtime.receive("Operação de Telegram revisada")
                        request = outer._runtime.request_approval(turn.id, ActionProposal("telegram", "apply", parameters, summary))
                    except (OSError, ValueError, TypeError, KeyError, RuntimeError, sqlite3.Error) as error:
                        message = str(error)[:300] if isinstance(error, ValueError) and not isinstance(error, (KeyError, RuntimeError)) else ""
                        return self._json(HTTPStatus.UNPROCESSABLE_ENTITY, {"error": "invalid_telegram_review", "message": message or "Revisão de Telegram indisponível. Confira token, ID numérico do chat, cofre e validade de cinco minutos."})
                    outer._note_requests[request.approval_id] = request
                    return self._json(HTTPStatus.CREATED, {**self._approval_payload(request), "autonomy": outer._panel_autonomy(request, service)})
                spec = reviewed_post(route.path)
                if spec is not None:
                    return self._reviewed(spec, route.path)
                if route.path in {"/v1/page-monitors/preview", "/v1/page-monitors/proposals", "/v1/page-monitors/reference", "/v1/page-monitors/discard"}:
                    payload = self._body()
                    if payload is None: return
                    service = outer._page_monitors
                    if service is None: return self._json(HTTPStatus.SERVICE_UNAVAILABLE, {"error": "page_monitors_unavailable"})
                    if payload.get("project_id") != service.project_id: return self._json(HTTPStatus.CONFLICT, {"error": "page_monitors_project_changed"})
                    try:
                        if route.path.endswith("/discard"):
                            service.discard()
                            for identifier, request in list(outer._note_requests.items()):
                                if request.proposal.capability == "page_monitors":
                                    outer._note_requests.pop(identifier)
                                    outer._runtime.cancel_request(request)
                            return self._json(HTTPStatus.OK, {"message": "Verificações/revisões descartadas. Referências salvas preservadas; envio já realizado pode ter ocorrido."})
                        if route.path.endswith("/reference"):
                            return self._json(HTTPStatus.OK, service.reference(payload.get("monitor_id")))
                        if route.path.endswith("/preview"):
                            return self._json(HTTPStatus.OK, service.prepare(payload.get("action"), payload))
                        if sum(request.proposal.capability == "page_monitors" for request in outer._note_requests.values()) >= 10: raise ValueError("Descarte aprovações anteriores.")
                        parameters = {"request_id": payload.get("request_id"), "payload_hash": payload.get("payload_hash")}
                        summary = service.summary(parameters)
                        turn = outer._runtime.receive("Monitoramento manual de página revisado")
                        request = outer._runtime.request_approval(turn.id, ActionProposal("page_monitors", "apply", parameters, summary))
                    except (OSError, ValueError, TypeError, KeyError, RuntimeError, RecursionError, sqlite3.Error):
                        return self._json(HTTPStatus.UNPROCESSABLE_ENTITY, {"error": "invalid_page_monitor", "message": "Revisão inválida/indisponível. Confira URL HTTPS pública única, título, limite de dez monitores, pesquisa habilitada, estado/referência e validade de cinco minutos."})
                    outer._note_requests[request.approval_id] = request
                    return self._json(HTTPStatus.CREATED, self._approval_payload(request))
                if route.path in {"/v1/research/preview", "/v1/research/synthesis-preview", "/v1/research/proposals", "/v1/research/discard"}:
                    payload = self._body()
                    if payload is None: return
                    if outer._research is None: return self._json(HTTPStatus.SERVICE_UNAVAILABLE, {"error": "research_unavailable"})
                    if payload.get("project_id") != outer._research.project_id: return self._json(HTTPStatus.CONFLICT, {"error": "research_project_changed"})
                    try:
                        if route.path.endswith("/discard"):
                            outer._research.discard(keep_sources=payload.get("keep_sources") is True)
                            for identifier, request in list(outer._note_requests.items()):
                                if request.proposal.capability in {"research", "research_settings", "research_synthesis"}:
                                    outer._note_requests.pop(identifier)
                                    outer._runtime.cancel_request(request)
                            return self._json(HTTPStatus.OK, {"message": "Pesquisa cancelada/descartada. Envio já realizado não pode ser desfeito."})
                        if route.path.endswith("/synthesis-preview"):
                            return self._json(HTTPStatus.OK, outer._research.preview_synthesis(payload.get("source_ids"), payload.get("question"), payload.get("criteria"), payload.get("profile_id")))
                        if route.path.endswith("/preview"):
                            return self._json(HTTPStatus.OK, outer._research.preview(payload.get("kind"), payload.get("value")))
                        from .web_research import digest
                        action = payload.get("action")
                        if action == "save": parameters = {"settings": outer._research.validate_settings(payload.get("settings")), "settings_hash": digest(outer._research.settings())}
                        elif action in {"fetch", "synthesize"}: parameters = {"request_id": payload.get("request_id"), "payload_hash": payload.get("payload_hash")}
                        else: raise ValueError("Ação de pesquisa inválida.")
                        if sum(request.proposal.capability in {"research", "research_settings", "research_synthesis"} for request in outer._note_requests.values()) >= 10: raise ValueError("Descarte aprovações anteriores.")
                        summary = outer._research.summary(action, parameters)
                        turn = outer._runtime.receive("Pesquisa externa revisada")
                        request = outer._runtime.request_approval(turn.id, ActionProposal("research_settings" if action == "save" else "research_synthesis" if action == "synthesize" else "research", action, parameters, summary))
                    except (OSError, ValueError, TypeError, KeyError, RuntimeError, RecursionError, OllamaError):
                        return self._json(HTTPStatus.UNPROCESSABLE_ENTITY, {"error": "invalid_research_action", "message": "Revisão inválida/indisponível. Confira fontes lidas (não trechos de busca), seleção até três, pergunta, perfil ou modelo de IA, HTTPS público e validade de cinco minutos."})
                    outer._note_requests[request.approval_id] = request
                    return self._json(HTTPStatus.CREATED, self._approval_payload(request))
                if route.path == "/v1/vision/window-capture":
                    payload = self._body()
                    if payload is None: return
                    if outer._window_capture is None or not outer._window_capture.available():
                        return self._json(HTTPStatus.SERVICE_UNAVAILABLE, {"error": "window_capture_unavailable", "message": "A captura automática da janela ativa só existe no Windows."})
                    try:
                        return self._json(HTTPStatus.OK, outer._window_capture.capture())
                    except (ValueError, OSError) as error:
                        message = str(error)[:300] if isinstance(error, ValueError) else ""
                        return self._json(HTTPStatus.UNPROCESSABLE_ENTITY, {"error": "window_capture_failed", "message": message or "Não foi possível capturar a janela ativa."})
                if route.path in {"/v1/vision/preview", "/v1/vision/proposals", "/v1/vision/models", "/v1/vision/discard"}:
                    payload = self._body()
                    if payload is None: return
                    if outer._vision is None: return self._json(HTTPStatus.SERVICE_UNAVAILABLE, {"error": "vision_unavailable"})
                    if payload.get("project_id") != outer._vision.project_id: return self._json(HTTPStatus.CONFLICT, {"error": "vision_project_changed"})
                    try:
                        if route.path.endswith("/discard"):
                            outer._vision.discard()
                            outer._note_requests = {key: request for key, request in outer._note_requests.items() if request.proposal.capability not in {"vision", "vision_settings"}}
                            return self._json(HTTPStatus.OK, {"message": "Revisões visuais descartadas; solicitação já enviada pode continuar no Ollama."})
                        if route.path.endswith("/models"):
                            return self._json(HTTPStatus.OK, {"models": outer._vision.models()})
                        if route.path.endswith("/preview"):
                            return self._json(HTTPStatus.OK, outer._vision.preview(payload.get("png"), payload.get("prompt"), payload.get("source"), payload.get("profile_id")))
                        from .vision import digest
                        action = payload.get("action")
                        if action == "save": parameters = {"settings": outer._vision.validate_settings(payload.get("settings")), "settings_hash": digest(outer._vision.settings())}
                        elif action == "pull": parameters = {"settings_hash": digest(outer._vision.settings())}
                        elif action == "analyze": parameters = {"request_id": payload.get("request_id"), "payload_hash": payload.get("payload_hash")}
                        else: raise ValueError("Ação visual inválida.")
                        summary = outer._vision.summary(action, parameters)
                        turn = outer._runtime.receive("Visão local revisada")
                        request = outer._runtime.request_approval(turn.id, ActionProposal("vision" if action == "analyze" else "vision_settings", action, parameters, summary))
                    except (OSError, ValueError, TypeError, KeyError, RuntimeError) as exc:
                        message = str(exc)[:300] if isinstance(exc, ValueError) and not isinstance(exc, (KeyError, RuntimeError)) else ""
                        return self._json(HTTPStatus.UNPROCESSABLE_ENTITY, {"error": "invalid_vision_action", "message": message or "Visão indisponível ou revisão inválida. Confira preferências, modelo visual instalado e PNG até 768 × 768 / 512 KiB."})
                    outer._note_requests[request.approval_id] = request
                    return self._json(HTTPStatus.CREATED, self._approval_payload(request))
                if route.path in {"/v1/agenda/preview", "/v1/agenda/parse", "/v1/agenda/proposals", "/v1/agenda/discard"}:
                    payload = self._body()
                    if not isinstance(payload, dict) or outer._agenda is None:
                        return self._json(HTTPStatus.UNPROCESSABLE_ENTITY, {"error": "agenda_unavailable"})
                    try:
                        if route.path.endswith("/discard"):
                            outer._agenda.discard()
                            outer._note_requests = {key: request for key, request in outer._note_requests.items() if request.proposal.capability != "agenda"}
                            return self._json(HTTPStatus.OK, {"message": "Revisões de agenda descartadas."})
                        if route.path.endswith("/preview"):
                            return self._json(HTTPStatus.OK, outer._agenda.prepare(payload.get("action"), payload.get("parameters")))
                        if route.path.endswith("/parse"):
                            return self._json(HTTPStatus.OK, outer._agenda.parse(payload.get("text"), payload.get("zone")))
                        parameters = {"draft_id": payload.get("draft_id"), "draft_hash": payload.get("draft_hash")}
                        summary = outer._agenda.summary(parameters)
                        turn = outer._runtime.receive("Agenda local revisada")
                        request = outer._runtime.request_approval(turn.id, ActionProposal("agenda", "apply", parameters, summary))
                    except (OSError, ValueError, TypeError, KeyError, OverflowError, RuntimeError) as exc:
                        return self._json(HTTPStatus.UNPROCESSABLE_ENTITY, {"error": "invalid_agenda_action", "message": str(exc)[:400]})
                    outer._note_requests[request.approval_id] = request
                    return self._json(HTTPStatus.CREATED, self._approval_payload(request))
                if route.path in {"/v1/semantic/preview", "/v1/semantic/proposals", "/v1/semantic/discard", "/v1/semantic/models"}:
                    payload = self._body()
                    if not isinstance(payload, dict) or outer._semantic is None:
                        return self._json(HTTPStatus.UNPROCESSABLE_ENTITY, {"error": "semantic_unavailable"})
                    try:
                        if route.path.endswith("/discard"):
                            outer._semantic.discard()
                            outer._note_requests = {key: request for key, request in outer._note_requests.items() if request.proposal.capability != "semantic"}
                            return self._json(HTTPStatus.OK, {"message": "Revisões/resultados descartados; requisição em andamento no Ollama pode continuar até retornar."})
                        if route.path.endswith("/models"):
                            from .ollama import OllamaClient
                            settings = outer._semantic.settings()
                            return self._json(HTTPStatus.OK, {"models": OllamaClient(settings["url"], settings["model"], timeout_s=5).models()})
                        if route.path.endswith("/preview"):
                            if outer._memory is None or outer._notes is None or outer._tasks is None: raise ValueError("Índice textual indisponível.")
                            outer._memory.refresh(outer._notes, outer._tasks, outer._runtime.recent_messages(100), notebook=ProjectNotebook(outer._backups.data_dir) if outer._backups else None)
                            return self._json(HTTPStatus.OK, outer._semantic.preview(payload.get("action"), payload.get("entry_ids") if payload.get("action") == "build" else payload.get("query"), payload.get("profile_id")))
                        from .semantic_memory import digest
                        action = payload.get("action")
                        if action == "save": parameters = {"settings": outer._semantic.validate_settings(payload.get("settings"))}
                        elif action == "pull": parameters = {"settings_hash": digest(outer._semantic.settings())}
                        elif action in {"build", "query"}: parameters = {"request_id": payload.get("request_id"), "payload_hash": payload.get("payload_hash")}
                        elif action == "clear": parameters = {}
                        else: raise ValueError("Ação semântica inválida.")
                        summary = outer._semantic.summary(action, parameters)
                        turn = outer._runtime.receive("Memória semântica local revisada")
                        request = outer._runtime.request_approval(turn.id, ActionProposal("semantic", action, parameters, summary))
                    except (OSError, ValueError, TypeError, KeyError, RuntimeError, sqlite3.Error, MemoryError, OllamaError) as exc:
                        return self._json(HTTPStatus.UNPROCESSABLE_ENTITY, {"error": "invalid_semantic_action", "message": str(exc)[:400]})
                    outer._note_requests[request.approval_id] = request
                    return self._json(HTTPStatus.CREATED, self._approval_payload(request))
                if route.path in {"/v1/plan-assistant/preview", "/v1/plan-assistant/proposals", "/v1/plan-assistant/discard", "/v1/plan-assistant/suggest-tools"}:
                    payload = self._body()
                    if not isinstance(payload, dict) or outer._planner is None:
                        return self._json(HTTPStatus.UNPROCESSABLE_ENTITY, {"error": "planner_unavailable"})
                    try:
                        if route.path.endswith("/suggest-tools"):
                            return self._json(HTTPStatus.OK, outer._planner.suggest_tools(payload.get("goal")))
                        if route.path.endswith("/preview"):
                            return self._json(HTTPStatus.OK, outer._planner.preview(payload.get("goal"), payload.get("tools"), payload.get("profile_id")))
                        if route.path.endswith("/discard"):
                            outer._planner.discard()
                            outer._note_requests = {key: request for key, request in outer._note_requests.items() if request.proposal.capability != "planner"}
                            return self._json(HTTPStatus.OK, {"message": "Prévia/rascunho descartados; inferência em andamento pode continuar até retornar, sem executar ferramentas."})
                        summary = outer._planner.summary(payload.get("request_id"), payload.get("payload_hash"))
                        turn = outer._runtime.receive("Solicitar rascunho de plano à IA")
                        request = outer._runtime.request_approval(turn.id, ActionProposal("planner", "generate", {"request_id": payload.get("request_id"), "payload_hash": payload.get("payload_hash")}, summary))
                    except (OSError, ValueError, TypeError, KeyError, RuntimeError) as exc:
                        return self._json(HTTPStatus.UNPROCESSABLE_ENTITY, {"error": "invalid_planner_request", "message": str(exc)[:400]})
                    outer._note_requests[request.approval_id] = request
                    return self._json(HTTPStatus.CREATED, self._approval_payload(request))
                if route.path in {"/v1/plan-proposals", "/v1/plans/discard"}:
                    payload = self._body()
                    if not isinstance(payload, dict) or outer._plans is None or outer._mcp is None:
                        return self._json(HTTPStatus.UNPROCESSABLE_ENTITY, {"error": "plans_unavailable"})
                    if route.path.endswith("/discard"):
                        outer._plans.discard_drafts()
                        outer._mcp.invalidate_calls()
                        outer._note_requests = {key: request for key, request in outer._note_requests.items() if request.proposal.capability != "plans" and not (request.proposal.capability == "mcp" and request.proposal.action == "call")}
                        return self._json(HTTPStatus.OK, {"message": "Revisões pendentes descartadas."})
                    try:
                        action = payload.get("action")
                        capability = "plans"
                        if action == "create":
                            parameters = outer._plans.prepare_creation(payload.get("title"), payload.get("steps"))
                            summary = f"Salvar plano revisado com {len(payload['steps'])} etapas MCP. Não executar etapas. Argumentos ficam no arquivo e backup do projeto sem criptografia."
                        elif action == "step":
                            parameters = outer._plans.prepare_step(payload.get("plan_id"), payload.get("revision"))
                            summary = f"Iniciar UMA etapa MCP do plano revisado. Argumentos SHA-256 {parameters['arguments_hash']}. Não avançar automaticamente nem repetir; conferir efeitos externos antes de revisar a etapa."
                            capability, action = "mcp", "call"
                        elif action in {"pause", "resume", "cancel", "review"}:
                            parameters = {key: payload.get(key) for key in ("plan_id", "revision", "step_id", "note")}
                            summary = {"pause": "Pausar plano; não iniciar próximas etapas nem desfazer a chamada corrente.", "resume": "Retomar plano; cada etapa ainda exige nova aprovação.", "cancel": "Cancelar plano e solicitar interrupção da sua chamada corrente, se houver. Não desfaz efeitos já realizados.", "review": "Registrar revisão humana da etapa conforme a nota informada. Isto não é verificação automática do efeito externo; libera apenas a preparação revisada da próxima etapa."}[action]
                        else: raise ValueError("Ação de plano inválida.")
                        turn = outer._runtime.receive("Plano de execução revisável")
                        request = outer._runtime.request_approval(turn.id, ActionProposal(capability, action, parameters, summary))
                    except (OSError, ValueError, TypeError, KeyError, RuntimeError) as exc:
                        return self._json(HTTPStatus.UNPROCESSABLE_ENTITY, {"error": "invalid_plan_action", "message": str(exc)[:400]})
                    outer._note_requests[request.approval_id] = request
                    return self._json(HTTPStatus.CREATED, self._approval_payload(request))
                if route.path in {"/v1/mcp/cancel", "/v1/mcp/discard", "/v1/mcp/validate", "/v1/mcp/proposals"}:
                    payload = self._body()
                    if outer._mcp is None or not isinstance(payload, dict):
                        return self._json(HTTPStatus.UNPROCESSABLE_ENTITY, {"error": "mcp_unavailable"})
                    if route.path.endswith("/cancel"):
                        outer._mcp.cancel()
                        return self._json(HTTPStatus.ACCEPTED, {"message": "Cancelamento solicitado; confira o resultado e possíveis efeitos do processo."})
                    if route.path.endswith("/discard"):
                        outer._mcp.invalidate_calls()
                        outer._note_requests = {key: request for key, request in outer._note_requests.items() if request.proposal.capability != "mcp"}
                        return self._json(HTTPStatus.OK, {"message": "Revisões MCP pendentes descartadas."})
                    if route.path.endswith("/validate"):
                        try:
                            from .mcp_arguments import validate_arguments
                            binding, schema = outer._mcp.definition(payload.get("server"), payload.get("tool"))
                            validate_arguments(schema, payload.get("arguments"))
                        except (OSError, ValueError, TypeError) as exc:
                            return self._json(HTTPStatus.UNPROCESSABLE_ENTITY, {"error": "invalid_mcp_arguments", "message": str(exc)[:400]})
                        return self._json(HTTPStatus.OK, {"valid": True, "binding": binding})
                    try:
                        action = payload.get("action")
                        if action == "call":
                            parameters = outer._mcp.prepare_call(payload.get("server"), payload.get("tool"), payload.get("arguments"))
                            summary = f"Executar UMA chamada MCP {payload['server'][:80]}/{payload['tool'][:120]} com os argumentos revisados (SHA-256 {parameters['arguments_hash']}). O processo não tem sandbox; efeitos externos não são verificados automaticamente."
                        else:
                            summary = outer._mcp.summary(action, payload)
                            parameters = {"servers": payload["servers"], "enabled": payload["enabled"]} if action == "save" else {} if action == "install_validator" else {"server": payload.get("server"), "binding": outer._mcp.binding(payload.get("server"))}
                        turn = outer._runtime.receive("Configuração/descoberta MCP local")
                        request = outer._runtime.request_approval(turn.id, ActionProposal("mcp", action, parameters, summary))
                    except (OSError, ValueError, TypeError, KeyError, RuntimeError) as exc:
                        return self._json(HTTPStatus.UNPROCESSABLE_ENTITY, {"error": "invalid_mcp_action", "message": str(exc)[:400]})
                    outer._note_requests[request.approval_id] = request
                    return self._json(HTTPStatus.CREATED, self._approval_payload(request))
                if route.path in {"/v1/apple-health/preview", "/v1/apple-health/cancel", "/v1/apple-health/query", "/v1/apple-health/proposals"}:
                    payload = self._body()
                    if outer._apple_health is None or not isinstance(payload, dict):
                        return self._json(HTTPStatus.UNPROCESSABLE_ENTITY, {"error": "apple_health_unavailable"})
                    try:
                        if route.path.endswith("/preview"):
                            outer._apple_health.preview(payload.get("path"))
                        elif route.path.endswith("/cancel"):
                            outer._apple_health.cancel()
                        elif route.path.endswith("/query"):
                            outer._apple_health.query(payload.get("topic"), payload.get("start"), payload.get("end"))
                        else:
                            action = payload.get("action")
                            if action not in {"import_preview", "install_parser"}: raise ValueError("Ação inválida.")
                            summary = outer._apple_health.proposal_summary(action, payload.get("preview_id"))
                            turn = outer._runtime.receive("Apple Saúde local")
                            request = outer._runtime.request_approval(turn.id, ActionProposal("apple_health", action, {"preview_id": payload.get("preview_id")} if action == "import_preview" else {}, summary))
                            outer._note_requests[request.approval_id] = request
                            return self._json(HTTPStatus.CREATED, self._approval_payload(request))
                    except (ValueError, RuntimeError, OSError, TypeError) as exc:
                        return self._json(HTTPStatus.UNPROCESSABLE_ENTITY, {"error": "invalid_health_action", "message": str(exc)[:400]})
                    return self._json(HTTPStatus.ACCEPTED, outer._apple_health.status())
                if route.path in {"/v1/workout-preview", "/v1/workout-proposals"}:
                    payload = self._body()
                    if not isinstance(payload, dict) or outer._backups is None:
                        return self._json(HTTPStatus.UNPROCESSABLE_ENTITY, {"error": "invalid_workout_import"})
                    try:
                        preview, _ = Workouts(outer._backups.data_dir).preview(payload.get("path"), payload.get("source", ""))
                        if route.path == "/v1/workout-preview":
                            return self._json(HTTPStatus.OK, preview)
                        if payload.get("fingerprint") != preview["fingerprint"]:
                            raise ValueError("Arquivo mudou; faça nova prévia.")
                        turn = outer._runtime.receive("Importar treinos locais")
                        summary = f"Importar {preview['added']} treinos, ignorar {preview['duplicates']} repetidos; total {preview['total']}. Fonte: {preview['source'] or 'declarada no arquivo'}. Sem IA ou rede."
                        request = outer._runtime.request_approval(turn.id, ActionProposal("health", "import_workouts", {key: preview[key] for key in ("path", "source", "fingerprint")}, summary))
                    except (ValueError, RuntimeError, OSError, TypeError, csv.Error) as exc:
                        return self._json(HTTPStatus.UNPROCESSABLE_ENTITY, {"error": "invalid_workout_import", "message": str(exc)[:400]})
                    outer._note_requests[request.approval_id] = request
                    return self._json(HTTPStatus.CREATED, self._approval_payload(request))
                if route.path == "/v1/memory/maintenance-proposals":
                    payload = self._body()
                    if not isinstance(payload, dict) or payload.get("action") not in {"reindex", "rollback"}:
                        return self._json(HTTPStatus.UNPROCESSABLE_ENTITY, {"error": "invalid_memory_action"})
                    summary = "Reconstruir índice local com snapshot anterior; preservar originais e exclusões." if payload["action"] == "reindex" else "Restaurar e congelar índice anterior, incluindo retenção e exclusões daquele snapshot. Não restaurar notas/tarefas originais."
                    try:
                        turn = outer._runtime.receive("Manutenção da memória")
                        request = outer._runtime.request_approval(turn.id, ActionProposal("memory", payload["action"], {}, summary))
                    except (ValueError, RuntimeError):
                        return self._json(HTTPStatus.UNPROCESSABLE_ENTITY, {"error": "memory_unavailable"})
                    outer._note_requests[request.approval_id] = request
                    return self._json(HTTPStatus.CREATED, self._approval_payload(request))
                if route.path == "/v1/productivity-proposals":
                    payload = self._body()
                    if not isinstance(payload, dict) or payload.get("action") not in ProductivityHub.ACTIONS:
                        return self._json(HTTPStatus.UNPROCESSABLE_ENTITY, {"error": "invalid_productivity_action"})
                    try:
                        turn = outer._runtime.receive("Produtividade local")
                        summary = "Alterar produtividade do projeto: " + json.dumps(payload, ensure_ascii=False)[:420]
                        request = outer._runtime.request_approval(turn.id, ActionProposal("productivity", payload["action"], payload, summary))
                    except (ValueError, RuntimeError):
                        return self._json(HTTPStatus.UNPROCESSABLE_ENTITY, {"error": "invalid_productivity_action"})
                    outer._note_requests[request.approval_id] = request
                    return self._json(HTTPStatus.CREATED, self._approval_payload(request))
                if route.path == "/v1/meeting-proposals":
                    payload = self._body()
                    if not isinstance(payload, dict) or payload.get("action") not in {"save", "draft", "suggest", "apply", "relabel"}:
                        return self._json(HTTPStatus.UNPROCESSABLE_ENTITY, {"error": "invalid_meeting"})
                    try:
                        turn = outer._runtime.receive("Reunião local")
                        proposal_params = payload
                        if payload["action"] == "save":
                            summary = "Salvar a transcrição revisada no projeto atual."
                        elif payload["action"] in {"draft", "suggest", "relabel"}:
                            service = outer._meetings_service()
                            if service is not None:
                                summary, proposal_params = service.prepare_proposal(payload["action"], payload)
                            else:
                                if payload["action"] == "relabel" or payload.get("profile_id"):
                                    raise ValueError("Ação indisponível sem serviço de reuniões.")
                                summary = (
                                    "Enviar a transcrição salva ao Ollama local para gerar um rascunho de ata."
                                    if payload["action"] == "draft"
                                    else "Enviar toda a transcrição ao Ollama local para extrair sugestões; não criar tarefas ou decisões."
                                )
                        else:
                            text = payload.get("text", "")
                            assignee = payload.get("assignee", "")
                            due = payload.get("due_date", "")
                            if not all(isinstance(v, str) for v in (text, assignee, due)):
                                raise ValueError("Campos inválidos")
                            summary = f"Registrar apenas este item revisado: {text[:220]} | Responsável: {assignee or 'não informado'} | Prazo: {due or 'não informado'}"
                        request = outer._runtime.request_approval(turn.id, ActionProposal("meetings", payload["action"], proposal_params, summary))
                    except (ValueError, RuntimeError) as exc:
                        return self._json(HTTPStatus.UNPROCESSABLE_ENTITY, {"error": "invalid_meeting", "message": str(exc)[:300]})
                    outer._note_requests[request.approval_id] = request
                    return self._json(HTTPStatus.CREATED, self._approval_payload(request))
                if route.path == "/v1/note-deletions":
                    return self._create_delete_proposal()
                if route.path == "/v1/task-completions":
                    return self._create_completion_proposal()
                if route.path == "/v1/task-updates":
                    return self._create_update_proposal()
                if route.path == "/v1/task-deletions":
                    return self._create_delete_task_proposal()
                if route.path.startswith("/v1/conversation-commands/") and route.path.endswith(("/confirm", "/discard")):
                    return self._conversation_command(route.path)
                if route.path.startswith("/v1/note-proposals/") and route.path.endswith("/confirm"):
                    return self._confirm_note(route.path)
                if route.path.startswith("/v1/note-deletions/") and route.path.endswith("/confirm"):
                    return self._confirm_note(route.path)
                if route.path.startswith("/v1/task-proposals/") and route.path.endswith("/confirm"):
                    return self._confirm_note(route.path)
                if route.path.startswith("/v1/task-completions/") and route.path.endswith("/confirm"):
                    return self._confirm_note(route.path)
                if route.path.startswith("/v1/task-updates/") and route.path.endswith("/confirm") or route.path.startswith("/v1/task-deletions/") and route.path.endswith("/confirm"):
                    return self._confirm_note(route.path)
                if route.path.startswith("/v1/routine-") and route.path.endswith("/confirm"):
                    return self._confirm_note(route.path)
                if route.path.startswith("/v1/context-proposals/") and route.path.endswith("/confirm"):
                    return self._confirm_context(route.path)
                if route.path.startswith("/v1/contexts/") and route.path.endswith("/discard"):
                    return self._discard_context(route.path)
                if route.path != "/v1/turns":
                    return self._json(HTTPStatus.NOT_FOUND, {"error": "not_found"})
                payload = self._body()
                if payload is None:
                    return
                text = payload.get("text") if isinstance(payload, dict) else None
                context_id = payload.get("context_id") if isinstance(payload, dict) else None
                if context_id is not None and not isinstance(context_id, str):
                    return self._json(HTTPStatus.UNPROCESSABLE_ENTITY, {"error": "invalid_context"})
                if outer._commands is not None and payload.get("project_id") is not None and payload["project_id"] != outer._commands.project_id:
                    return self._json(HTTPStatus.CONFLICT, {"error": "command_project_changed"})
                # Text that came from outside (a Telegram message copied into the Conversa) is
                # "external": the autonomy policy then always asks for the card (docs/AUTONOMY.md).
                origin = payload.get("origin", "user") if isinstance(payload, dict) else "user"
                if origin not in ("user", "external"):
                    return self._json(HTTPStatus.UNPROCESSABLE_ENTITY, {"error": "invalid_turn"})
                if outer._commands is not None and outer._commands.recognizes(text):
                    if payload.get("project_id") != outer._commands.project_id:
                        return self._json(HTTPStatus.CONFLICT, {"error": "command_project_changed"})
                    if context_id is not None and context_id not in outer._confirmed_contexts:
                        return self._json(HTTPStatus.UNPROCESSABLE_ENTITY, {"error": "invalid_context"})
                    return self._native_turn(text, payload.get("time_zone"), origin)
                agent = outer._agent_mode_service()
                if agent is not None and origin == "user":
                    try:
                        if agent.status().get("enabled"):
                            ran = agent.run(text, origin="user", channel="conversa")
                            ran["pending"] = outer._store_agent_pending(ran)
                            result = outer._runtime.process_local_reply(text, ran["reply"])
                            return self._json(HTTPStatus.CREATED, {"id": result.turn.id, "status": result.turn.status, "routing": "agent", "context_consumed": False, "command": None, "autonomy": None, "agent": ran, "response": {"id": result.response.id, "turn_id": result.turn.id, "role": result.response.role, "content": result.response.content, "kind": result.response.kind}})
                    except Exception as exc:
                        result = outer._runtime.process_local_reply(text, "Modo agente: " + str(exc)[:240])
                        return self._json(HTTPStatus.CREATED, {"id": result.turn.id, "status": result.turn.status, "routing": "agent", "context_consumed": False, "command": None, "autonomy": None, "response": {"id": result.response.id, "turn_id": result.turn.id, "role": result.response.role, "content": result.response.content, "kind": result.response.kind}})
                context = "" if context_id is None else outer._confirmed_contexts.pop(context_id, None)
                if context is None:
                    return self._json(HTTPStatus.UNPROCESSABLE_ENTITY, {"error": "invalid_context"})
                try:
                    result = outer._runtime.process_turn(text, context=context)
                except (TypeError, ValueError):
                    return self._json(HTTPStatus.UNPROCESSABLE_ENTITY, {"error": "invalid_turn"})
                self._json(HTTPStatus.CREATED, {"id": result.turn.id, "status": result.turn.status, "context_consumed": context_id is not None, "response": {
                    "id": result.response.id, "turn_id": result.response.turn_id, "role": result.response.role,
                    "content": result.response.content, "kind": result.response.kind,
                }})

            def _reviewed(self, spec, path):
                """preview / proposals / discard (plus extras) for a capability described in api_reviewed."""
                payload = self._body()
                if payload is None: return
                service = getattr(outer, spec.attribute)
                if service is None: return self._json(HTTPStatus.SERVICE_UNAVAILABLE, {"error": spec.unavailable})
                try:
                    suffix = path.rpartition("/")[2]
                    for extra, method, key in spec.extras:
                        if suffix == extra:
                            return self._json(HTTPStatus.OK, getattr(service, method)(payload.get(key)))
                    if suffix == "discard":
                        service.discard()
                        for identifier, request in list(outer._note_requests.items()):
                            if request.proposal.capability == spec.capability:
                                outer._note_requests.pop(identifier)
                                outer._runtime.cancel_request(request)
                        return self._json(HTTPStatus.OK, {"message": spec.discarded})
                    if suffix == "preview":
                        return self._json(HTTPStatus.OK, service.prepare(payload.get("action", spec.default_action), payload))
                    if sum(request.proposal.capability == spec.capability for request in outer._note_requests.values()) >= 5: raise ValueError("Descarte aprovações anteriores.")
                    parameters = {"request_id": payload.get("request_id"), "payload_hash": payload.get("payload_hash")}
                    summary = service.summary(parameters)
                    turn = outer._runtime.receive(spec.received)
                    request = outer._runtime.request_approval(turn.id, ActionProposal(spec.capability, service.action(parameters), parameters, summary))
                except (OSError, ValueError, TypeError, KeyError, RuntimeError, sqlite3.Error) as error:
                    message = str(error)[:300] if isinstance(error, ValueError) and not isinstance(error, (KeyError, RuntimeError)) else ""
                    return self._json(HTTPStatus.UNPROCESSABLE_ENTITY, {"error": spec.error, "message": message or spec.fallback})
                outer._note_requests[request.approval_id] = request
                return self._json(HTTPStatus.CREATED, self._approval_payload(request))

            def _native_turn(self, text, zone, origin="user"):
                if not isinstance(text, str) or not text.strip() or len(text) > 10_000:
                    return self._json(HTTPStatus.UNPROCESSABLE_ENTITY, {"error": "invalid_turn"})
                outer._expire_commands()
                timer = outer._runtime.observability.stages.timer()
                with timer.stage("route"):
                    outcome = outer._commands.prepare(text, zone)
                request, review, decision = None, outcome.get("review"), None
                if outcome.get("routing") == "approved_plan":
                    ran = outer._execute_approved_plan(zone, origin, max_level=1)
                    result = outer._runtime.process_local_reply(text, ran["reply"])
                    command = None
                    if ran.get("needs_app_confirmation") and ran.get("proposal"):
                        command = {"approval": {"approval_id": ran["proposal"].get("approval_id")}, "preview": {}, "project_id": outer._commands.project_id, "expires_in": 300}
                    return self._json(HTTPStatus.CREATED, {"id": result.turn.id, "status": result.turn.status, "routing": "approved_plan", "context_consumed": False, "command": command, "autonomy": None, "response": {"id": result.response.id, "turn_id": result.turn.id, "role": result.response.role, "content": result.response.content, "kind": result.response.kind}})
                try:
                    if review:
                        with timer.stage("approval"):
                            parameters = {"request_id": review["request_id"], "payload_hash": review["payload_hash"]}
                            turn = outer._runtime.receive("Ação local revisada na conversa")
                            request = outer._runtime.request_approval(turn.id, ActionProposal("commands", "apply", parameters, outer._commands.summary(parameters)))
                            decision = outer._autonomy_decision(review, origin)
                    message = outcome["message"]
                    if decision is not None and decision.auto:
                        doing = f"fazendo sozinho (autonomia, nível {decision.level}); o resultado vem logo abaixo e 'desfazer' volta."
                        step = "preparei uma proposta para revisão. Nada foi executado. Confirme no cartão; 'sim' não confirma."
                        # A routine step keeps its "Passo N de M" and what to send next.
                        message = message.replace(step, doing) if step in message else doing[:1].upper() + doing[1:]
                    result = outer._runtime.process_local_reply(text, message, timer=timer)
                except (ValueError, OSError, sqlite3.Error):
                    if review: outer._commands.discard({"request_id": review["request_id"]})
                    if request:
                        try: outer._runtime.cancel_request(request)
                        except (ValueError, OSError, sqlite3.Error): pass
                    return self._json(HTTPStatus.UNPROCESSABLE_ENTITY, {"error": "native_command_unavailable"})
                command = None
                if request and decision is not None and decision.auto:
                    return self._json(HTTPStatus.CREATED, outer._autonomous_command(request, review, decision, result, outcome["routing"]))
                if request:
                    outer._note_requests[request.approval_id] = request
                    outer._command_requests[request.approval_id] = {"request": request, "turn_id": result.turn.id, "expires": time.monotonic() + 300}
                    command = {"approval": self._approval_payload(request), "preview": {key: review[key] for key in ("capability", "action", "data")}, "project_id": outer._commands.project_id, "expires_in": 300}
                autonomy = decision.public() if decision is not None else None
                return self._json(HTTPStatus.CREATED, {"id": result.turn.id, "status": result.turn.status, "routing": outcome["routing"], "context_consumed": False, "command": command, "autonomy": autonomy, "response": {"id": result.response.id, "turn_id": result.turn.id, "role": result.response.role, "content": result.response.content, "kind": result.response.kind}})

            def _conversation_command(self, path):
                payload = self._body()
                if payload is None: return
                if outer._commands is None or payload.get("project_id") != outer._commands.project_id:
                    return self._json(HTTPStatus.CONFLICT, {"error": "command_project_changed"})
                outer._expire_commands()
                identifier = path.rsplit("/", 1)[0].rsplit("/", 1)[-1]
                item = outer._command_requests.get(identifier)
                token = payload.get("token")
                if not item or not isinstance(token, str) or not compare_digest(token, item["request"].token):
                    return self._json(HTTPStatus.UNPROCESSABLE_ENTITY, {"error": "invalid_approval"})
                # Retire the public route before dispatch: retry cannot repeat an effect.
                outer._command_requests.pop(identifier, None)
                outer._note_requests.pop(identifier, None)
                try:
                    if path.endswith("/discard"):
                        outer._commands.discard(item["request"].proposal.parameters)
                        receipt = outer._runtime.cancel_request(item["request"])
                    else: receipt = outer._runtime.confirm_and_execute(item["request"])
                except (ValueError, OSError, sqlite3.Error):
                    return self._json(HTTPStatus.CONFLICT, {"error": "command_result_unavailable", "message": "Resultado indisponível; confira os dados e auditoria antes de repetir."})
                finally:
                    outer._commands.discard(item["request"].proposal.parameters)
                recorded = True
                try: outer._runtime.command_feedback(item["turn_id"], receipt)
                except (ValueError, OSError, sqlite3.Error): recorded = False
                return self._json(HTTPStatus.OK, {"id": receipt.id, "state": receipt.state, "message": receipt.message, "history_recorded": recorded})

            def _suggest_memory_context(self) -> None:
                payload = self._body()
                if payload is None:
                    return
                if not isinstance(payload, dict):
                    return self._json(HTTPStatus.UNPROCESSABLE_ENTITY, {"error": "invalid_suggestion_query"})
                if outer._memory is not None and outer._notes is not None and outer._tasks is not None:
                    try:
                        outer._memory.refresh(
                            outer._notes,
                            outer._tasks,
                            outer._runtime.recent_messages(100),
                            notebook=ProjectNotebook(outer._backups.data_dir) if outer._backups else None,
                        )
                    except MemoryError:
                        return self._json(HTTPStatus.SERVICE_UNAVAILABLE, {"error": "memory_unavailable"})
                from .context_suggestions import suggest_context

                try:
                    result = suggest_context(
                        str(payload.get("query") or ""),
                        memory=outer._memory,
                        documents=outer._documents,
                        max_tokens=payload.get("max_tokens", 1024),
                        limit=payload.get("limit", 8),
                    )
                except ValueError as exc:
                    return self._json(
                        HTTPStatus.UNPROCESSABLE_ENTITY,
                        {"error": "invalid_suggestion_query", "message": str(exc)[:200]},
                    )
                return self._json(HTTPStatus.OK, result)

            def _create_context_proposal(self) -> None:
                payload = self._body()
                raw_entry_ids = payload.get("entry_ids", []) if isinstance(payload, dict) else None
                raw_chunk_ids = payload.get("document_chunk_ids", []) if isinstance(payload, dict) else None
                if (
                    not isinstance(raw_entry_ids, list)
                    or not isinstance(raw_chunk_ids, list)
                    or not 1 <= len(raw_entry_ids) + len(raw_chunk_ids) <= 8
                    or any(not isinstance(eid, str) or not eid or len(eid) > 100 for eid in raw_entry_ids)
                    or any(not isinstance(cid, str) or not cid or len(cid) > 100 for cid in raw_chunk_ids)
                ):
                    return self._json(HTTPStatus.UNPROCESSABLE_ENTITY, {"error": "invalid_context"})
                if raw_entry_ids and (outer._memory is None or outer._notes is None or outer._tasks is None):
                    return self._json(HTTPStatus.UNPROCESSABLE_ENTITY, {"error": "invalid_context"})
                if raw_chunk_ids and outer._documents is None:
                    return self._json(HTTPStatus.UNPROCESSABLE_ENTITY, {"error": "invalid_context"})
                if outer._capabilities.status("local_ai").state.value != "ready":
                    return self._json(HTTPStatus.CONFLICT, {"error": "local_ai_unavailable"})
                selected = ()
                if raw_entry_ids:
                    try:
                        outer._memory.refresh(outer._notes, outer._tasks, outer._runtime.recent_messages(100), notebook=ProjectNotebook(outer._backups.data_dir) if outer._backups else None)
                        selected = outer._memory.entries(raw_entry_ids)
                    except MemoryError:
                        return self._json(HTTPStatus.SERVICE_UNAVAILABLE, {"error": "memory_unavailable"})
                    if len(selected) != len(set(raw_entry_ids)):
                        return self._json(HTTPStatus.UNPROCESSABLE_ENTITY, {"error": "invalid_context"})
                doc_chunks = []
                if raw_chunk_ids:
                    doc_chunks = outer._documents.get_chunks(raw_chunk_ids)
                    if len(doc_chunks) != len(set(raw_chunk_ids)):
                        return self._json(HTTPStatus.UNPROCESSABLE_ENTITY, {"error": "invalid_context"})
                parts = [f"[{entry.source}] {entry.title}:\n{entry.excerpt}" for entry in selected]
                parts.extend(f"[document] {chunk['title']}:\n{chunk['text']}" for chunk in doc_chunks)
                context = "\n\n".join(parts)
                if not context or len(context) > 6_000:
                    return self._json(HTTPStatus.UNPROCESSABLE_ENTITY, {"error": "invalid_context"})
                approval_id, token = token_urlsafe(16), token_urlsafe(32)
                outer._context_requests[approval_id] = _ContextRequest(token, context)
                entries_payload = [{"id": entry.id, "source": entry.source, "title": entry.title, "excerpt": entry.excerpt} for entry in selected]
                for chunk in doc_chunks:
                    entries_payload.append({"id": chunk["chunk_id"], "source": "document", "title": chunk["title"], "excerpt": chunk["text"][:1000]})
                return self._json(HTTPStatus.CREATED, {
                    "approval_id": approval_id,
                    "token": token,
                    "entries": entries_payload,
                })

            def _memory_list(self) -> None:
                if outer._memory is None or outer._notes is None or outer._tasks is None:
                    return self._json(HTTPStatus.SERVICE_UNAVAILABLE, {"error": "memory_unavailable"})
                try:
                    outer._memory.refresh(outer._notes, outer._tasks, outer._runtime.recent_messages(100), notebook=ProjectNotebook(outer._backups.data_dir) if outer._backups else None)
                    entries = outer._memory.list()
                except MemoryError:
                    return self._json(HTTPStatus.SERVICE_UNAVAILABLE, {"error": "memory_unavailable"})
                return self._json(HTTPStatus.OK, {"entries": [self._memory_entry_payload(entry) for entry in entries]})

            def _memory_graph(self) -> None:
                """Read-only map of how memory items relate; computed per request, nothing stored."""
                if outer._memory is None or outer._notes is None or outer._tasks is None:
                    return self._json(HTTPStatus.SERVICE_UNAVAILABLE, {"error": "memory_unavailable"})
                try:
                    outer._memory.refresh(outer._notes, outer._tasks, outer._runtime.recent_messages(100), notebook=ProjectNotebook(outer._backups.data_dir) if outer._backups else None)
                    graph = build_graph(outer._memory.list())
                except MemoryError:
                    return self._json(HTTPStatus.SERVICE_UNAVAILABLE, {"error": "memory_unavailable"})
                return self._json(HTTPStatus.OK, graph)

            def _create_memory_exclusion_proposal(self) -> None:
                payload = self._body(); entry_id = payload.get("entry_id") if isinstance(payload, dict) else None
                if outer._memory is None or not isinstance(entry_id, str): return self._json(HTTPStatus.UNPROCESSABLE_ENTITY, {"error": "invalid_memory_entry"})
                entry = outer._memory.entries([entry_id])
                if len(entry) != 1: return self._json(HTTPStatus.UNPROCESSABLE_ENTITY, {"error": "invalid_memory_entry"})
                approval_id, token = token_urlsafe(16), token_urlsafe(32)
                outer._memory_exclusion_requests[approval_id] = _MemoryExclusionRequest(token, entry[0])
                return self._json(HTTPStatus.CREATED, {"approval_id": approval_id, "token": token, "entry": self._memory_entry_payload(entry[0])})

            def _confirm_memory_exclusion(self, path: str) -> None:
                approval_id = path.rsplit("/", 1)[0].rsplit("/", 1)[-1]; payload = self._body(); token = payload.get("token") if isinstance(payload, dict) else None
                request = outer._memory_exclusion_requests.pop(approval_id, None)
                if outer._memory is None or request is None or not isinstance(token, str) or not compare_digest(token, request.token) or not outer._memory.exclude(request.entry.id): return self._json(HTTPStatus.UNPROCESSABLE_ENTITY, {"error": "invalid_memory_entry"})
                if outer._commands is not None:
                    try: outer._commands.record_memory_exclusion(request.entry.id)
                    except (ValueError, OSError, TypeError, KeyError, sqlite3.Error): outer._commands._undo_clear()
                return self._json(HTTPStatus.OK, {"message": "Item removido apenas do índice de memória."})

            def _restore_memory_exclusion(self, path: str) -> None:
                entry_id = path.rsplit("/", 1)[0].rsplit("/", 1)[-1]
                if outer._memory is None or not outer._memory.include(entry_id): return self._json(HTTPStatus.UNPROCESSABLE_ENTITY, {"error": "invalid_memory_entry"})
                return self._json(HTTPStatus.OK, {"message": "Item será incluído na próxima atualização do índice."})

            def _set_memory_retention(self) -> None:
                payload = self._body(); value = payload.get("conversation_retention") if isinstance(payload, dict) else None
                if outer._memory is None or isinstance(value, bool) or not isinstance(value, int): return self._json(HTTPStatus.UNPROCESSABLE_ENTITY, {"error": "invalid_retention"})
                try: outer._memory.set_conversation_retention(value)
                except MemoryError: return self._json(HTTPStatus.UNPROCESSABLE_ENTITY, {"error": "invalid_retention"})
                return self._json(HTTPStatus.OK, {"conversation_retention": value})

            @staticmethod
            def _memory_entry_payload(entry: MemoryEntry) -> dict[str, str]:
                return {"id": entry.id, "source": entry.source, "title": entry.title, "excerpt": entry.excerpt}

            def _confirm_context(self, path: str) -> None:
                approval_id = path.rsplit("/", 1)[0].rsplit("/", 1)[-1]
                payload = self._body()
                token = payload.get("token") if isinstance(payload, dict) else None
                request = outer._context_requests.pop(approval_id, None)
                if request is None or not isinstance(token, str) or not compare_digest(token, request.token):
                    return self._json(HTTPStatus.UNPROCESSABLE_ENTITY, {"error": "invalid_context"})
                context_id = token_urlsafe(24)
                outer._confirmed_contexts[context_id] = request.context
                return self._json(HTTPStatus.OK, {"context_id": context_id, "message": "Contexto confirmado para a próxima pergunta."})

            def _discard_context(self, path: str) -> None:
                context_id = path.rsplit("/", 1)[0].rsplit("/", 1)[-1]
                if outer._confirmed_contexts.pop(context_id, None) is None:
                    return self._json(HTTPStatus.UNPROCESSABLE_ENTITY, {"error": "invalid_context"})
                return self._json(HTTPStatus.OK, {"message": "Contexto descartado."})

            def _backup_preview(self) -> None:
                payload = self._body(); path = payload.get("path") if isinstance(payload, dict) else None
                if outer._backups is None or not isinstance(path, str): return self._json(HTTPStatus.UNPROCESSABLE_ENTITY, {"error": "invalid_backup"})
                try: value = outer._backups.preview(Path(path))
                except (OSError, ValueError, zipfile.BadZipFile): return self._json(HTTPStatus.UNPROCESSABLE_ENTITY, {"error": "invalid_backup"})
                return self._json(HTTPStatus.OK, value)

            def _backup_restore(self) -> None:
                if outer._ai_providers and outer._ai_providers.busy:
                    return self._json(HTTPStatus.CONFLICT, {"error": "ai_job_in_progress"})
                if outer._calendars and outer._calendars.status()["busy"]:
                    return self._json(HTTPStatus.CONFLICT, {"error": "calendar_job_in_progress"})
                if outer._page_monitors and outer._page_monitors.status()["busy"]:
                    return self._json(HTTPStatus.CONFLICT, {"error": "page_monitor_job_in_progress"})
                if outer._vision and outer._vision.status()["busy"]:
                    return self._json(HTTPStatus.CONFLICT, {"error": "vision_job_in_progress"})
                if outer._research and outer._research.status()["busy"]:
                    return self._json(HTTPStatus.CONFLICT, {"error": "research_job_in_progress"})
                if outer._vision: outer._vision.discard()
                if outer._semantic and outer._semantic.busy:
                    return self._json(HTTPStatus.CONFLICT, {"error": "semantic_job_in_progress"})
                if outer._semantic: outer._semantic.discard()
                if outer._agenda: outer._agenda.discard()
                if outer._mcp and outer._mcp.busy:
                    return self._json(HTTPStatus.CONFLICT, {"error": "mcp_job_in_progress"})
                if outer._mcp: outer._mcp.invalidate_calls()
                if outer._planner: outer._planner.discard()
                if outer._apple_health and outer._apple_health.status()["busy"]:
                    return self._json(HTTPStatus.CONFLICT, {"error": "health_job_in_progress"})
                if outer._apple_health:
                    outer._apple_health.cancel()  # A restore invalidates all ephemeral previews.
                payload = self._body(); path = payload.get("path") if isinstance(payload, dict) else None
                if outer._backups is None or not isinstance(path, str): return self._json(HTTPStatus.UNPROCESSABLE_ENTITY, {"error": "invalid_backup"})
                if outer._calendars: outer._calendars.reset()
                if outer._ai_providers:
                    outer._ai_providers.discard()
                    for identifier, request in list(outer._note_requests.items()):
                        if request.proposal.capability == "ai_providers": outer._note_requests.pop(identifier)
                if outer._developer:
                    outer._developer.reset()
                    for identifier, request in list(outer._note_requests.items()):
                        if request.proposal.capability == "developer": outer._note_requests.pop(identifier)
                if outer._plugins:
                    outer._plugins.reset()
                    for identifier, request in list(outer._note_requests.items()):
                        if request.proposal.capability == "plugins": outer._note_requests.pop(identifier)
                if outer._geo:
                    outer._geo.reset()
                    for identifier, request in list(outer._note_requests.items()):
                        if request.proposal.capability == "geo": outer._note_requests.pop(identifier)
                if outer._telegram:
                    outer._telegram.reset()
                    for identifier, request in list(outer._note_requests.items()):
                        if request.proposal.capability == "telegram": outer._note_requests.pop(identifier)
                if outer._agents:
                    outer._agents.reset()
                    for identifier, request in list(outer._note_requests.items()):
                        if request.proposal.capability == "agents": outer._note_requests.pop(identifier)
                if outer._proactive:
                    outer._proactive.reset()
                    for identifier, request in list(outer._note_requests.items()):
                        if request.proposal.capability == "proactive": outer._note_requests.pop(identifier)
                if outer._learning:
                    outer._learning.reset()
                    for identifier, request in list(outer._note_requests.items()):
                        if request.proposal.capability == "learning": outer._note_requests.pop(identifier)
                if outer._page_monitors: outer._page_monitors.schedules.recover(resume=False)
                try: safety = outer._backups.restore(Path(path))
                except (OSError, ValueError, zipfile.BadZipFile): return self._json(HTTPStatus.UNPROCESSABLE_ENTITY, {"error": "invalid_backup"})
                if outer._research: outer._research.discard()
                if outer._ai_providers: outer._ai_providers.publish()
                if outer._calendars: outer._calendars.reset()
                if outer._page_monitors:
                    outer._page_monitors.discard()
                    outer._page_monitors.schedules.recover(resume=False)
                    outer._page_monitors.publish()
                if outer._commands:
                    outer._commands.discard_all()
                    outer._command_requests.clear()
                outer._note_requests = {key: request for key, request in outer._note_requests.items() if request.proposal.capability not in {"meetings", "plans", "mcp", "planner", "semantic", "agenda", "vision", "vision_settings", "commands", "research", "research_settings", "research_synthesis", "page_monitors", "calendar_accounts", "google_calendar", "outlook_calendar"}}
                if outer._research: outer._research.publish()
                if outer._vision: outer._vision.publish()
                if outer._agenda:
                    for summary, receipt in outer._agenda.recover():
                        outer._runtime.record_scheduled_effect(summary, receipt)
                if outer._plans:
                    try: outer._plans.recover()
                    except (OSError, ValueError, TypeError, KeyError):
                        outer._capabilities.publish(CapabilityStatus("plans", CapabilityState.DEGRADED, "Planos restaurados indisponíveis; outros dados preservados. Confira o arquivo de planos antes de reiniciar."))
                if outer._agents:
                    try: outer._agents.recover()
                    except (OSError, ValueError, TypeError, KeyError):
                        outer._capabilities.publish(CapabilityStatus("agents", CapabilityState.DEGRADED, "Agentes restaurados indisponíveis; outros dados preservados."))
                return self._json(HTTPStatus.OK, {"safety_backup": str(safety)})

            def _create_note_proposal(self) -> None:
                payload = self._body()
                content = payload.get("content") if isinstance(payload, dict) else None
                if not isinstance(content, str) or not content.strip() or len(content) > 10_000:
                    return self._json(HTTPStatus.UNPROCESSABLE_ENTITY, {"error": "invalid_note"})
                try:
                    turn = outer._runtime.receive(f"Criar nota local: {content}")
                    proposal = ActionProposal("notes", "create", {"content": content}, "Salvar esta nota apenas no armazenamento local.")
                    request = outer._runtime.request_approval(turn.id, proposal)
                except (TypeError, ValueError, RuntimeError):
                    return self._json(HTTPStatus.UNPROCESSABLE_ENTITY, {"error": "invalid_note"})
                outer._note_requests[request.approval_id] = request
                return self._json(HTTPStatus.CREATED, self._approval_payload(request))

            def _confirm_note(self, path: str) -> None:
                approval_id = path.rsplit("/", 1)[0].rsplit("/", 1)[-1]
                payload = self._body()
                token = payload.get("token") if isinstance(payload, dict) else None
                request = outer._note_requests.get(approval_id)
                if request and request.proposal.capability == "commands":
                    return self._json(HTTPStatus.CONFLICT, {"error": "use_conversation_confirmation"})
                if request is None or not isinstance(token, str) or not compare_digest(token, request.token):
                    return self._json(HTTPStatus.UNPROCESSABLE_ENTITY, {"error": "invalid_approval"})
                released = outer._auto_requests.pop(approval_id, None)
                if released is not None and (outer._autonomy is None or not outer._autonomy.still_allows(released[0])):
                    # Parar or the group was switched off between the review and this run.
                    outer._note_requests.pop(approval_id, None)
                    try: outer._runtime.cancel_request(request)
                    except (ValueError, OSError, sqlite3.Error): pass
                    return self._json(HTTPStatus.CONFLICT, {"error": "autonomy_changed", "message": "A autonomia mudou antes de executar; nada foi feito. Prepare de novo e confirme."})
                panel_undo = outer._commands is not None and request.proposal.capability in {"notes", "tasks"}
                snapshot = self._panel_snapshot(request.proposal) if panel_undo else None
                panel_change = outer._commands is not None and request.proposal.capability in PANEL_CLEARING
                change_snapshot = outer._commands.panel_snapshot(request.proposal) if panel_change else None
                try:
                    if request.proposal.capability == "semantic" and request.proposal.action in {"build", "query"} and outer._memory and outer._notes and outer._tasks:
                        outer._memory.refresh(outer._notes, outer._tasks, outer._runtime.recent_messages(100), notebook=ProjectNotebook(outer._backups.data_dir) if outer._backups else None)
                    mark = None if released is None else {"autonomy_level": released[0].level, "autonomy_group": released[0].group}
                    receipt = outer._runtime.confirm_and_execute(request, autonomy=mark)
                except (ValueError, RuntimeError, MemoryError, OSError, sqlite3.Error):
                    return self._json(HTTPStatus.UNPROCESSABLE_ENTITY, {"error": "invalid_approval"})
                outer._note_requests.pop(approval_id, None)
                if released is not None:
                    outer._autonomy.record(released[0], request.proposal.capability, released[1], str(receipt.state), receipt.message)
                if panel_undo:
                    # The panel action joins the RAM undo list; undoing is a new reviewed proposal in Conversa.
                    try: outer._commands.record_panel_action(request.proposal, receipt, snapshot)
                    except (ValueError, OSError, TypeError, KeyError): outer._commands._undo_clear()
                if panel_change:
                    # Agenda, Rotinas and Reuniões (phase 15): same RAM list, still undone by a reviewed proposal.
                    try: outer._commands.record_panel_change(request.proposal, receipt, change_snapshot)
                    except (ValueError, OSError, TypeError, KeyError): outer._commands._undo_clear()
                return self._json(HTTPStatus.OK, {"id": receipt.id, "state": receipt.state, "message": receipt.message, "job_id": receipt.evidence.get("job_id")})

            def _panel_snapshot(self, proposal):
                """What a panel deletion is about to remove, read just before it runs (RAM only, for undo)."""
                try:
                    if proposal.capability == "notes" and proposal.action == "delete" and outer._notes is not None:
                        return outer._notes.read(proposal.parameters.get("note_id"))
                    if proposal.capability == "tasks" and proposal.action == "delete" and outer._tasks is not None:
                        return next((dict(item) for item in outer._tasks.list() if item["id"] == proposal.parameters.get("task_id")), None)
                except (ValueError, OSError, TypeError, KeyError):
                    return None
                return None

            def _create_delete_proposal(self) -> None:
                payload = self._body()
                note_id = payload.get("note_id") if isinstance(payload, dict) else None
                if outer._notes is None or not isinstance(note_id, str) or outer._notes.read(note_id) is None:
                    return self._json(HTTPStatus.UNPROCESSABLE_ENTITY, {"error": "invalid_note"})
                try:
                    turn = outer._runtime.receive(f"Excluir nota local: {note_id}")
                    proposal = ActionProposal("notes", "delete", {"note_id": note_id}, "Excluir esta nota do armazenamento local.")
                    request = outer._runtime.request_approval(turn.id, proposal)
                except (TypeError, ValueError, RuntimeError):
                    return self._json(HTTPStatus.UNPROCESSABLE_ENTITY, {"error": "invalid_note"})
                outer._note_requests[request.approval_id] = request
                return self._json(HTTPStatus.CREATED, self._approval_payload(request))

            def _create_task_proposal(self) -> None:
                payload = self._body()
                title = payload.get("title") if isinstance(payload, dict) else None
                due_date = payload.get("due_date") if isinstance(payload, dict) else None
                if not isinstance(title, str) or not title.strip() or len(title) > 500 or due_date is not None and not isinstance(due_date, str):
                    return self._json(HTTPStatus.UNPROCESSABLE_ENTITY, {"error": "invalid_task"})
                return self._task_request("create", {"title": title.strip(), "due_date": due_date}, "Criar esta tarefa apenas no armazenamento local.")

            def _create_completion_proposal(self) -> None:
                payload = self._body()
                task_id = payload.get("task_id") if isinstance(payload, dict) else None
                if outer._tasks is None or not isinstance(task_id, str) or not any(item["id"] == task_id and item["status"] == "open" for item in outer._tasks.list()):
                    return self._json(HTTPStatus.UNPROCESSABLE_ENTITY, {"error": "invalid_task"})
                return self._task_request("complete", {"task_id": task_id}, "Marcar esta tarefa local como concluída.")

            def _create_update_proposal(self) -> None:
                payload = self._body()
                task_id = payload.get("task_id") if isinstance(payload, dict) else None
                title = payload.get("title") if isinstance(payload, dict) else None
                due_date = payload.get("due_date") if isinstance(payload, dict) else None
                if outer._tasks is None or not isinstance(task_id, str) or not isinstance(title, str) or not title.strip() or len(title) > 500 or due_date is not None and not isinstance(due_date, str):
                    return self._json(HTTPStatus.UNPROCESSABLE_ENTITY, {"error": "invalid_task"})
                return self._task_request("update", {"task_id": task_id, "title": title.strip(), "due_date": due_date}, "Atualizar esta tarefa local.")

            def _create_delete_task_proposal(self) -> None:
                payload = self._body()
                task_id = payload.get("task_id") if isinstance(payload, dict) else None
                if outer._tasks is None or not isinstance(task_id, str) or not any(item["id"] == task_id for item in outer._tasks.list()):
                    return self._json(HTTPStatus.UNPROCESSABLE_ENTITY, {"error": "invalid_task"})
                return self._task_request("delete", {"task_id": task_id}, "Excluir esta tarefa do armazenamento local.")

            def _task_request(self, action: str, parameters: dict[str, object], summary: str) -> None:
                try:
                    turn = outer._runtime.receive(f"Tarefa local: {action}")
                    request = outer._runtime.request_approval(turn.id, ActionProposal("tasks", action, parameters, summary))
                except (TypeError, ValueError, RuntimeError):
                    return self._json(HTTPStatus.UNPROCESSABLE_ENTITY, {"error": "invalid_task"})
                outer._note_requests[request.approval_id] = request
                return self._json(HTTPStatus.CREATED, self._approval_payload(request))

            def _routine_create(self) -> None:
                payload=self._body(); title=payload.get("title") if isinstance(payload,dict) else None; frequency=payload.get("frequency") if isinstance(payload,dict) else None
                if not isinstance(title,str) or not title.strip() or frequency not in {"weekly","monthly"}: return self._json(HTTPStatus.UNPROCESSABLE_ENTITY,{"error":"invalid_routine"})
                return self._routine_request("create", {"title":title.strip(),"frequency":frequency}, "Criar esta rotina local.")
            def _routine_delete(self) -> None:
                payload=self._body(); routine_id=payload.get("routine_id") if isinstance(payload,dict) else None
                if outer._routines is None or not isinstance(routine_id,str) or outer._routines.get(routine_id) is None: return self._json(HTTPStatus.UNPROCESSABLE_ENTITY,{"error":"invalid_routine"})
                return self._routine_request("delete", {"routine_id":routine_id}, "Excluir esta rotina local.")
            def _routine_task(self) -> None:
                payload=self._body(); routine_id=payload.get("routine_id") if isinstance(payload,dict) else None; routine=outer._routines.get(routine_id) if outer._routines and isinstance(routine_id,str) else None
                if routine is None: return self._json(HTTPStatus.UNPROCESSABLE_ENTITY,{"error":"invalid_routine"})
                raw_date = payload.get("due_date")
                try:
                    from datetime import date
                    due = date.fromisoformat(raw_date) if raw_date is not None else date.today()
                    if due > date.today(): raise ValueError()
                except (TypeError, ValueError):
                    return self._json(HTTPStatus.UNPROCESSABLE_ENTITY, {"error": "invalid_occurrence_date"})
                occurrence = outer._routines.occurrence(routine_id, today=due)
                return self._task_request("create", occurrence, f"Criar ocorrência da rotina com prazo {occurrence['due_date']}; uma por período.")
            def _routine_request(self, action: str, parameters: dict[str, object], summary: str) -> None:
                try:
                    turn=outer._runtime.receive(f"Rotina local: {action}"); request=outer._runtime.request_approval(turn.id,ActionProposal("routines",action,parameters,summary))
                except (TypeError,ValueError,RuntimeError): return self._json(HTTPStatus.UNPROCESSABLE_ENTITY,{"error":"invalid_routine"})
                outer._note_requests[request.approval_id]=request; return self._json(HTTPStatus.CREATED,self._approval_payload(request))

            @staticmethod
            def _approval_payload(request: ApprovalRequest) -> dict[str, Any]:
                # Token only crosses the authenticated loopback boundary. The Tauri layer retains it;
                # React receives only the preview and approval id.
                return {
                    "approval_id": request.approval_id,
                    "token": request.token,
                    "proposal": {"id": request.proposal.id, "summary": request.proposal.summary},
                }

            def _authorized(self) -> bool:
                prefix = "Bearer "
                value = self.headers.get("Authorization", "")
                if not value.startswith(prefix) or not compare_digest(value[len(prefix) :], outer._token):
                    self._json(HTTPStatus.UNAUTHORIZED, {"error": "unauthorized"})
                    return False
                return True

            def _body(self) -> dict[str, Any] | None:
                try:
                    length = int(self.headers.get("Content-Length", ""))
                except ValueError:
                    self._json(HTTPStatus.BAD_REQUEST, {"error": "invalid_content_length"})
                    return None
                limit = 1024 * 1024 if urlparse(self.path).path in {"/v1/meeting-proposals", "/v1/vision/preview"} else outer._MAX_BODY_BYTES
                if not 0 <= length <= limit:
                    self._json(HTTPStatus.REQUEST_ENTITY_TOO_LARGE, {"error": "body_too_large"})
                    return None
                try:
                    value = json.loads(self.rfile.read(length))
                except (UnicodeDecodeError, json.JSONDecodeError, RecursionError):
                    self._json(HTTPStatus.BAD_REQUEST, {"error": "invalid_json"})
                    return None
                if not isinstance(value, dict):
                    self._json(HTTPStatus.BAD_REQUEST, {"error": "json_object_required"})
                    return None
                return value

            def _json(self, status: HTTPStatus, payload: dict[str, Any]) -> None:
                observability = getattr(outer._runtime, "observability", None)
                if status >= 400 and observability is not None:
                    # The program's own log keeps only the route group and the error code, never
                    # the message, the query or the body (see observability).
                    # Unknown or unauthenticated paths are arbitrary text: they are logged as "api".
                    parts = urlparse(self.path).path.split("/")
                    known = len(parts) > 2 and status not in {401, 404, 405, 413}
                    code = payload.get("error") if isinstance(payload, dict) else None
                    observability.events.record(
                        "error" if status >= 500 else "warning",
                        parts[2].replace("-", "_") if known else "api",
                        code if isinstance(code, str) else f"http_{int(status)}",
                    )
                body = json.dumps(payload, separators=(",", ":")).encode()
                self.send_response(status)
                self.send_header("Content-Type", "application/json; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                self.wfile.write(body)

            def _html(self, status: HTTPStatus, html_text: str) -> None:
                body = html_text.encode("utf-8")
                self.send_response(status)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Security-Policy", "default-src 'self' 'unsafe-inline'")
                self.send_header("Content-Length", str(len(body)))
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                self.wfile.write(body)

        return Handler
