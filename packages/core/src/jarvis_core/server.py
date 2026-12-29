"""Processo sidecar local que publica o core via handshake efêmero."""

from __future__ import annotations

import argparse
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import secrets
import time

from .capabilities import CapabilityRegistry, CapabilityState, CapabilityStatus
from .local_api import LocalApiServer
from .notes import LocalNoteExecutor
from .knowledge_graph import KnowledgeGraph
from .browser_forms import BrowserForms
from .gmail_draft import GmailDraftStore
from .gmail_draft_account import GmailDraftAccount
from .owner_voice import OwnerVoice
from .runtime import CoreRuntime
from .settings import Settings
from .storage import SQLiteRuntimeStore
from .tasks import LocalTaskExecutor
from .backups import LocalBackupService
from .routines import LocalRoutineExecutor
from .ai_providers import AIProviders
from .conversation import DeterministicResponder
from .memory import LocalMemoryIndex
from .projects import ProjectCatalog
from .project_notebook import ProjectNotebook
from .local_ai_settings import LocalAISettings
from .meetings import Meetings
from .productivity import ProductivityHub
from .command_routines import CommandRoutines
from .memory_maintenance import MemoryMaintenance
from .workouts import Workouts
from .apple_health import AppleHealth
from .mcp import LocalMCP
from .execution_plans import ExecutionPlans
from .plan_assistant import PlanAssistant
from .semantic_memory import SemanticMemory
from .agenda import LocalAgenda
from .vision import LocalVision
from .web_research import WebResearch
from .page_monitors import PageMonitors
from .external_calendars import ExternalCalendars
from .conversation_commands import ConversationCommands
from .media import UNSUPPORTED, MediaControl
from .telegram import Telegram
from .developer import DeveloperMode
from .plugins import PluginCatalog
from .geo import GeoPanel
from .gguf_models import GGUFModels
from .llama_server import LlamaServer
from .screen_time import ScreenTime
from .identity import IdentityStore
from .face_identity import FaceIdentity
from .window_capture import WindowCapture
from .app_update import AppUpdate
from .legacy_import import LegacyImport
from .learning_proposals import LearningProposals
from .proactive_assistant import ProactiveAssistant
from .reviewed_agents import ReviewedAgents
from .system_info import SystemInfo
from .autonomy import Autonomy
from .connector_sync import ConnectorSyncEngine
from .deep_research import DeepResearch
from .fact_extraction import FactExtractor
from .user_profile import UserProfile
from .rate_limits import CapabilityRateLimits
from .document_index import DocumentIndex
from .desktop import UNSUPPORTED as DESKTOP_UNSUPPORTED, DesktopControl


def _write_handshake(path: Path, server: LocalApiServer) -> None:
    """Publica URL/token atomicamente; o consumidor deve apagar o arquivo após ler."""
    if not path.is_absolute():
        raise ValueError("Arquivo de handshake deve usar caminho absoluto.")
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "url": server.url,
        "token": server.token,
        "issued_at": datetime.now(timezone.utc).isoformat(),
    }
    temporary = path.with_name(f".{path.name}.{secrets.token_hex(8)}.tmp")
    created = False
    try:
        # Restrict access at creation, not after writing the bearer token.
        # Windows keeps the inherited session-directory ACLs.
        descriptor = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        created = True
        with os.fdopen(descriptor, "w", encoding="utf-8") as stream:
            stream.write(json.dumps(payload, separators=(",", ":")))
        temporary.replace(path)
    finally:
        if created:
            temporary.unlink(missing_ok=True)


def start_server(handshake_file: Path | None = None, *, background: bool = False) -> LocalApiServer:
    """Compõe o core mínimo, inicia loopback e grava o material de sessão."""
    settings = Settings.from_environ(os.environ, home=Path.home())
    projects = ProjectCatalog(settings.data_dir)
    workspace = projects.workspace(projects.active().id)
    capabilities = CapabilityRegistry(("cloud_ai", "local_ai", "voice", "vision", "desktop", "notes", "tasks", "routines", "memory", "projects", "knowledge", "browser", "meetings", "productivity", "health", "apple_health", "mcp", "plans", "planner", "semantic", "media", "system_info"))
    capabilities.publish(CapabilityStatus("semantic", CapabilityState.READY, "Configuração de busca semântica local: desativada inicialmente, seleção e geração de vetores confirmadas."))
    capabilities.publish(CapabilityStatus("planner", CapabilityState.READY, "Rascunhos por IA local, com objetivo/schemas explicitamente selecionados; sem execução autônoma."))
    capabilities.publish(CapabilityStatus("plans", CapabilityState.READY, "Planos MCP por etapa, sempre com revisão humana."))
    capabilities.publish(CapabilityStatus("mcp", CapabilityState.READY, "Configuração MCP local: desativada inicialmente; descoberta somente após aprovação."))
    capabilities.publish(CapabilityStatus("apple_health", CapabilityState.READY, "Apple Saúde local: prévia, importação confirmada e consultas; parser opcional instalado pelo painel."))
    capabilities.publish(CapabilityStatus("health", CapabilityState.READY, "Treinos JSON/CSV locais com revisão; sem interpretação médica."))
    capabilities.publish(CapabilityStatus("productivity", CapabilityState.READY, "Foco, caixa de entrada e briefing locais."))
    capabilities.publish(CapabilityStatus("meetings", CapabilityState.READY, "Reuniões locais com confirmação."))
    capabilities.publish(CapabilityStatus("projects", CapabilityState.READY, "Caderno de projeto local disponível."))
    capabilities.publish(CapabilityStatus("notes", CapabilityState.READY, "Notas locais aguardam sua confirmação."))
    capabilities.publish(CapabilityStatus("tasks", CapabilityState.READY, "Tarefas locais aguardam sua confirmação."))
    capabilities.publish(CapabilityStatus("routines", CapabilityState.READY, "Rotinas locais aguardam sua confirmação."))
    capabilities.publish(CapabilityStatus("voice", CapabilityState.READY, "Push-to-talk local disponível; transcrição ainda não ativada."))
    capabilities.publish(CapabilityStatus("memory", CapabilityState.READY, "Índice local de notas, tarefas e conversas disponível sob consulta."))
    responder = DeterministicResponder(capabilities)
    rate_limits = CapabilityRateLimits(settings.data_dir)
    runtime = CoreRuntime(
        capabilities,
        store=SQLiteRuntimeStore(workspace / "runtime.sqlite3"),
        responder=responder,
        rate_limits=rate_limits,
    )
    local_ai = LocalAISettings(settings, runtime, capabilities)
    local_ai.apply()
    capabilities.publish(CapabilityStatus("ai_providers", CapabilityState.READY, "Perfis por projeto; configuração e cada geração exigem revisão. Nenhum provedor cloud é consultado ao iniciar."))
    from .nvidia_consent import NvidiaConsent

    nvidia_consent = NvidiaConsent(workspace)
    ai_providers = AIProviders(workspace, capabilities, runtime)
    ai_providers.consent = nvidia_consent
    runtime.register_executor("ai_providers", ai_providers)
    meetings = Meetings(workspace / "meetings", local_ai)
    runtime.register_executor("meetings", meetings)
    notes = LocalNoteExecutor(workspace / "notes")
    tasks = LocalTaskExecutor(workspace / "tasks")
    productivity = ProductivityHub(workspace, tasks)
    runtime.register_executor("productivity", productivity)
    capabilities.publish(
        CapabilityStatus(
            "pdf_reader",
            CapabilityState.READY,
            "Leitor passivo local de PDF com limite de páginas e tamanho; nenhum script é executado.",
        )
    )
    agenda = LocalAgenda(workspace, productivity)
    runtime.register_executor("agenda", agenda)
    for summary, receipt in agenda.recover():
        runtime.record_scheduled_effect(summary, receipt)
    capabilities.publish(CapabilityStatus("agenda", CapabilityState.DEGRADED if agenda.paused else CapabilityState.READY, "Agenda local com revisão, fuso IANA e lembretes na caixa local; sem calendário externo."))
    runtime.register_executor("notes", notes)
    knowledge = KnowledgeGraph(workspace, notes)
    capabilities.publish(CapabilityStatus("knowledge", CapabilityState.READY, "Grafo de conhecimento das suas notas: sugestões sob consulta, cada fato só é guardado após revisão e confirmação."))
    runtime.register_executor("knowledge", knowledge)
    browser = BrowserForms(capabilities)
    capabilities.publish(CapabilityStatus("browser", CapabilityState.READY, "Navegador passo a passo: cada abertura e cada envio de formulário exigem revisão e confirmação; senhas só em RAM, nunca guardadas."))
    runtime.register_executor("browser", browser)
    runtime.register_executor("tasks", tasks)
    routines = LocalRoutineExecutor(workspace / "routines")
    runtime.register_executor("routines", routines)
    notebook = ProjectNotebook(workspace)
    runtime.register_executor("projects", notebook)
    workouts = Workouts(workspace)
    runtime.register_executor("health", workouts)
    apple_health = AppleHealth(workspace)
    runtime.register_executor("apple_health", apple_health)
    mcp = LocalMCP(workspace)
    runtime.register_executor("mcp", mcp)
    plans = ExecutionPlans(workspace, mcp)
    try: plans.recover()
    except (OSError, ValueError, TypeError, KeyError):
        capabilities.publish(CapabilityStatus("plans", CapabilityState.DEGRADED, "Arquivo de planos inválido ou indisponível; originais preservados. Outros recursos permanecem disponíveis."))
    mcp.plans = plans
    runtime.register_executor("plans", plans)
    planner = PlanAssistant(mcp, local_ai)
    runtime.register_executor("planner", planner)
    memory = LocalMemoryIndex(workspace / "memory.sqlite3")
    runtime.register_executor("memory", MemoryMaintenance(memory, notes, tasks, runtime, workspace))
    semantic = SemanticMemory(workspace, memory)
    semantic.nvidia_consent = nvidia_consent
    runtime.register_executor("semantic", semantic)
    vision = LocalVision(workspace, capabilities)
    vision.nvidia_consent = nvidia_consent
    research = WebResearch(workspace, capabilities, local_ai=local_ai)
    runtime.register_executor("research", research)
    runtime.register_executor("research_settings", research)
    runtime.register_executor("research_synthesis", research)
    page_monitors = PageMonitors(workspace, capabilities, research)
    calendars = ExternalCalendars(workspace, capabilities)
    for capability in ("calendar_accounts", "google_calendar", "outlook_calendar"):
        runtime.register_executor(capability, calendars)
    productivity.page_alerts = page_monitors.schedules.alerts
    runtime.register_executor("page_monitors", page_monitors)
    runtime.register_executor("vision", vision)
    runtime.register_executor("vision_settings", vision)
    media = MediaControl(capabilities)
    if media.supported:
        capabilities.publish(CapabilityStatus("media", CapabilityState.READY, "Volume e teclas de mídia do Windows por comando revisado na conversa; nada é executado ao iniciar."))
    else:
        capabilities.publish(CapabilityStatus("media", CapabilityState.DISABLED, UNSUPPORTED))
    runtime.register_executor("media", media)
    telegram = Telegram(workspace, capabilities, productivity)
    capabilities.publish(CapabilityStatus("telegram", CapabilityState.READY, "Telegram: conexão não consultada ao iniciar; conectar e cada envio exigem revisão e confirmação."))
    runtime.register_executor("telegram", telegram)
    developer = DeveloperMode(settings.data_dir, local_ai=local_ai)
    capabilities.publish(CapabilityStatus("developer", CapabilityState.READY, "Modo Desenvolvedor: nada é criado ao iniciar; preparar uma cópia Git exige revisão e confirmação."))
    runtime.register_executor("developer", developer)
    plugins = PluginCatalog(settings.data_dir)
    capabilities.publish(CapabilityStatus("plugins", CapabilityState.READY, "Plugins: nada é carregado ou executado ao iniciar; aprovar um arquivo exige revisão do código e confirmação."))
    runtime.register_executor("plugins", plugins)
    geo = GeoPanel()
    capabilities.publish(CapabilityStatus("geo", CapabilityState.READY, "Olho de Deus: nenhuma consulta de rede ao iniciar; cada atualização exige revisão e confirmação."))
    runtime.register_executor("geo", geo)
    identity = IdentityStore(settings.data_dir)
    capabilities.publish(CapabilityStatus("identity", CapabilityState.READY, "Identidade: só estilo de texto, editada por você; salvar exige revisão e confirmação."))
    runtime.register_executor("identity", identity)
    face_identity = FaceIdentity(settings.data_dir)
    capabilities.publish(CapabilityStatus("face_identity", CapabilityState.READY, "Identificação facial local e opcional: nada é cadastrado sem consentimento e confirmação; compara só quando você pede."))
    runtime.register_executor("face_identity", face_identity)
    owner_voice = OwnerVoice(settings.data_dir)
    capabilities.publish(CapabilityStatus("owner_voice", CapabilityState.READY, "Voz do dono local e opcional: nada é cadastrado sem consentimento e confirmação; compara só quando você pede e não libera nenhuma ação."))
    runtime.register_executor("owner_voice", owner_voice)
    gmail_draft = GmailDraftAccount(workspace, capabilities, lambda token_source: GmailDraftStore(token_source=token_source))
    runtime.register_executor("gmail_draft", gmail_draft)
    app_update = AppUpdate(settings.data_dir)
    capabilities.publish(CapabilityStatus("app_update", CapabilityState.READY, "Atualização: nada é baixado; um instalador assinado e conferido só inicia com revisão e confirmação."))
    runtime.register_executor("app_update", app_update)
    legacy_import = LegacyImport(workspace, notes=notes, agenda=agenda, workouts=workouts)
    capabilities.publish(CapabilityStatus("legacy_import", CapabilityState.READY, "Importação do Jarvis 2.0: a origem só é lida; notas, agenda e treinos entram no projeto aberto depois de revisão e confirmação."))
    runtime.register_executor("legacy_import", legacy_import)
    documents = DocumentIndex(workspace)
    capabilities.publish(CapabilityStatus("documents", CapabilityState.READY, "Memória de documentos: pastas locais indexadas em trechos de ~512 tokens sob revisão e confirmação."))
    runtime.register_executor("documents", documents)
    deep_research = DeepResearch(documents, research=research, memory=memory, semantic=semantic)
    capabilities.publish(CapabilityStatus("deep_research", CapabilityState.READY, "Pesquisa profunda limitada (1 a 3 saltos) sobre documentos e fontes lidas, com citações verificáveis e revisão prévia."))
    runtime.register_executor("deep_research", deep_research)
    fact_extractor = FactExtractor(workspace)
    capabilities.publish(CapabilityStatus("fact_extraction", CapabilityState.READY, "Extração revisada de fatos das falas do usuário com citação literal verificada e memória de rejeições."))
    runtime.register_executor("fact_extraction", fact_extractor)
    user_profile = UserProfile(workspace)
    capabilities.publish(CapabilityStatus("user_profile", CapabilityState.READY, "Perfil editável do usuário ligado à Identidade; salvar exige revisão e confirmação e recusa segredos."))
    runtime.register_executor("user_profile", user_profile)
    connectors = ConnectorSyncEngine(workspace)
    capabilities.publish(CapabilityStatus("connectors", CapabilityState.READY, "Motor incremental somente leitura de conectores locais com checkpoint, deduplicação e sem credenciais em disco."))
    runtime.register_executor("connectors", connectors)
    gguf = GGUFModels(settings.data_dir)
    capabilities.publish(CapabilityStatus("gguf", CapabilityState.READY, "Modelos GGUF: nada é copiado, baixado ou executado ao iniciar; importar ou apagar exige revisão e confirmação."))
    runtime.register_executor("gguf", gguf)
    llama_server = LlamaServer(settings.data_dir, models=gguf)
    capabilities.publish(CapabilityStatus("llama_server", CapabilityState.READY, "Servidor llama.cpp: nada inicia sozinho; iniciar exige revisão e confirmação, e parar é sempre possível."))
    runtime.register_executor("llama_server", llama_server)
    screen_time = ScreenTime(settings.data_dir)
    capabilities.publish(CapabilityStatus("screen_time", CapabilityState.READY if screen_time.status()["supported"] else CapabilityState.DISABLED, "Tempo de tela: só o nome do programa em foco, por dia; nada liga sozinho, ligar exige revisão e confirmação, e parar é sempre possível." if screen_time.status()["supported"] else "Tempo de tela: só tem leitor no Windows."))
    runtime.register_executor("screen_time", screen_time)
    desktop = DesktopControl(capabilities)
    if desktop.supported:
        capabilities.publish(CapabilityStatus("desktop", CapabilityState.READY, "Abrir pastas conhecidas, último download, sites HTTPS e aplicativos listados por comando revisado na conversa; nada é aberto ao iniciar."))
    else:
        capabilities.publish(CapabilityStatus("desktop", CapabilityState.DISABLED, DESKTOP_UNSUPPORTED))
    runtime.register_executor("desktop", desktop)
    capabilities.publish(CapabilityStatus("system_info", CapabilityState.READY, "Diagnóstico local somente leitura sob consulta; nada é medido ao iniciar."))
    agents = ReviewedAgents(workspace, notes=notes, tasks=tasks, projects=notebook, plugins=plugins, local_ai=local_ai)
    try:
        agents.recover()
        capabilities.publish(CapabilityStatus("agents", CapabilityState.READY, "Agentes revisados: plano visível antes de iniciar e confirmação individual por passo."))
    except (OSError, ValueError, TypeError, KeyError):
        capabilities.publish(CapabilityStatus("agents", CapabilityState.DEGRADED, "Arquivo de agentes revisados inválido; originais preservados."))
    runtime.register_executor("agents", agents)
    proactive = ProactiveAssistant(
        workspace,
        runtime=runtime,
        capabilities=capabilities,
        tasks=tasks,
        productivity=productivity,
        agenda=agenda,
        plans=plans,
        plugins=plugins,
        agents=agents,
        system_info=SystemInfo(),
    )
    capabilities.publish(
        CapabilityStatus(
            "proactive",
            CapabilityState.READY,
            "Monitor de logs sob consulta e sugestões proativas somente como propostas revisadas.",
        )
    )
    runtime.register_executor("proactive", proactive)
    learning = LearningProposals(
        settings.data_dir,
        runtime=runtime,
        identity=identity,
        plugins=plugins,
        local_ai=local_ai,
    )
    capabilities.publish(
        CapabilityStatus(
            "learning",
            CapabilityState.READY,
            "Aprendizado proposto e seleção de plugins aprovados: somente rascunhos e propostas revisadas.",
        )
    )
    runtime.register_executor("learning", learning)
    command_routines = CommandRoutines(workspace)
    capabilities.publish(CapabilityStatus("command_routines", CapabilityState.READY, "Rotinas de comandos e regras de sugestão: salvar exige revisão; cada passo é preparado quando você pede e as regras só sugerem."))
    runtime.register_executor("command_routines", command_routines)
    productivity.rules = command_routines.rule_suggestions
    productivity.external = lambda: telegram.rule_items() + calendars.rule_items()
    commands = ConversationCommands(
        workspace, capabilities, notes, tasks, agenda, media=media, desktop=desktop, system=SystemInfo(),
        plugins=plugins, agents=agents, proactive=proactive, routines=command_routines,
        history=lambda days, zone: runtime.execution_history(days, zone),
        observability=runtime.observability_report,
        cognition=lambda days, zone: runtime.self_report(days, zone),
        panel_routines=routines, memory=memory, meetings=meetings,
    )
    capabilities.publish(CapabilityStatus("commands", CapabilityState.READY, "Comandos locais na conversa: revisão e confirmação, sem seleção de ações por IA."))
    runtime.register_executor("commands", commands)
    server = LocalApiServer(
        runtime,
        capabilities,
        notes=notes,
        tasks=tasks,
        routines=routines,
        backups=LocalBackupService(workspace),
        memory=memory,
        projects=projects,
        local_ai=local_ai,
        apple_health=apple_health,
        mcp=mcp,
        plans=plans,
        planner=planner,
        semantic=semantic,
        agenda=agenda,
        vision=vision,
        research=research,
        page_monitors=page_monitors,
        calendars=calendars,
        telegram=telegram,
        developer=developer,
        plugins=plugins,
        geo=geo,
        identity=identity,
        gguf=gguf,
        llama_server=llama_server,
        screen_time=screen_time,
        ai_providers=ai_providers,
        meetings=meetings,
        knowledge=knowledge,
        browser=browser,
        agents=agents,
        proactive=proactive,
        learning=learning,
        face_identity=face_identity,
        owner_voice=owner_voice,
        gmail_draft=gmail_draft,
        window_capture=WindowCapture(),
        app_update=app_update,
        legacy_import=legacy_import,
        documents=documents,
        deep_research=deep_research,
        fact_extractor=fact_extractor,
        user_profile=user_profile,
        connectors=connectors,
        autonomy=Autonomy(settings.data_dir, rate_limits=rate_limits),
        rate_limits=rate_limits,
        commands=commands,
    )
    server._profile_data_dir = settings.data_dir
    server.start()
    try:
        if background:
            from .core_attach import probe, write_attach

            if probe(settings.data_dir) is not None:
                server.stop()
                raise RuntimeError("Já existe um core local em execução.")
            write_attach(settings.data_dir, server.url, server.token, os.getpid())
        elif handshake_file is not None:
            _write_handshake(handshake_file, server)
        else:
            raise ValueError("Informe o arquivo de handshake ou o modo em segundo plano.")
    except Exception:
        server.stop()
        raise
    return server


def main() -> None:
    parser = argparse.ArgumentParser(description="Inicia o sidecar local do Jarvis 3.")
    parser.add_argument("--handshake-file", type=Path)
    parser.add_argument("--background", action="store_true")
    arguments = parser.parse_args()
    if not arguments.background and arguments.handshake_file is None:
        parser.error("Informe --handshake-file ou --background.")
    server = start_server(arguments.handshake_file, background=arguments.background)
    try:
        while True:
            time.sleep(5 if arguments.background else 1)
    except KeyboardInterrupt:
        pass
    finally:
        if arguments.background:
            from .core_attach import clear_attach
            from .settings import Settings

            clear_attach(Settings.from_environ(os.environ, home=Path.home()).data_dir)
        server.stop()


if __name__ == "__main__":
    main()
