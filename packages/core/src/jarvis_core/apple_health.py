"""Jobs canceláveis de saúde. Threads nunca acessam o runtime ou autorizam ações."""
from collections import deque
from contextlib import closing
import importlib.util
import importlib
from pathlib import Path
import secrets
import sqlite3
import subprocess
import sys
from threading import Event, RLock, Thread
import time

from . import apple_health_importer as adapter
from .receipts import EffectState, ExecutionReceipt
from .personal_health import PersonalHealthService
from datetime import datetime


class AppleHealth:
    def __init__(self, workspace: Path):
        self.destination = workspace / "health.sqlite3"
        self._lock = RLock()
        self._cancel = Event()
        self._thread = None
        self._closed = False
        self._busy = False
        self._preview = None
        self._preview_id = None
        self._state = {"state": "idle", "message": "Nenhum trabalho em andamento.", "processed": 0}
        self._receipts = deque()

    def _safe(self):
        if not self.destination.is_absolute() or self.destination.is_symlink():
            raise ValueError("Banco de saúde inválido.")

    def status(self):
        with self._lock:
            return {**self._state, "busy": self._busy, "parser_available": importlib.util.find_spec("defusedxml") is not None, "preview_id": self._preview_id,
                    "preview": {"counts": self._preview.counts, "duplicates": self._preview.duplicates, "already_present": self._preview.already_present, "conflicts": self._preview.conflicts, "total": self._preview.total} if self._preview else None}

    def _progress(self, value):
        with self._lock: self._state["processed"] = value

    def _launch(self, state, worker):
        with self._lock:
            if self._busy or self._closed: raise ValueError("Trabalho em andamento ou serviço encerrado.")
            self._busy = True
            self._cancel = Event()
            self._state = {"state": state, "message": "Processando localmente…", "processed": 0}
            def run():
                try:
                    worker(self._cancel)
                except adapter.ImportCancelled:
                    message = "Instalação interrompida; arquivos do ambiente podem ter sido alterados. Confira a disponibilidade do parser antes de repetir." if state == "installing" else "Cancelado; nenhuma importação foi confirmada por este trabalho."
                    with self._lock:
                        self._state.update(state="cancelled", message=message)
                        if state in {"importing", "installing"}:
                            receipt = ExecutionReceipt(EffectState.UNCERTAIN, message, {}) if state == "installing" else ExecutionReceipt(EffectState.FAILED, message, {"execution_skipped": True})
                            self._receipts.append(("Apple Saúde: trabalho cancelado", receipt))
                except Exception:
                    # Never include XML, health attributes, paths or pip output in logs/audit.
                    message = "Falha no trabalho de saúde. Confira formato, limites, dependência, permissões e espaço livre. Originais preservados; confira o histórico antes de repetir."
                    with self._lock:
                        self._state.update(state="failed", message=message)
                        if state in {"importing", "installing"}:
                            self._receipts.append(("Apple Saúde: falha", ExecutionReceipt(EffectState.UNCERTAIN, message, {})))
                finally:
                    with self._lock: self._busy = False
            self._thread = Thread(target=run, daemon=True, name="jarvis-apple-health")
            try: self._thread.start()
            except Exception:
                self._busy = False
                raise

    def preview(self, filename):
        if not isinstance(filename, str) or len(filename) > 4000 or filename.startswith(("\\\\", "//")):
            raise ValueError("Informe um arquivo local absoluto.")
        path = Path(filename)
        if not path.is_absolute() or path.is_symlink() or not path.is_file() or path.suffix.lower() not in {".xml", ".zip"}:
            raise ValueError("Selecione um XML/ZIP Apple Saúde local.")
        if importlib.util.find_spec("defusedxml") is None:
            raise ValueError("Instale o parser seguro pelo painel antes de importar.")
        self._safe()
        def read(cancel):
            with self._lock:
                if self._preview:
                    if not self._preview.close(): raise ValueError("Não foi possível limpar a prévia anterior.")
                    self._preview, self._preview_id = None, None
            stage = adapter.prepare_import(path, self.destination, cancel=cancel, progress=self._progress)
            with self._lock:
                if cancel.is_set() or self._closed:
                    stage.close()
                    raise adapter.ImportCancelled()
                self._preview, self._preview_id = stage, secrets.token_hex(16)
                self._state.update(state="ready", message="Prévia pronta. Revise contagens e conflitos antes de autorizar a gravação.")
        self._launch("reading", read)

    def proposal_summary(self, action, identifier=None):
        if action == "install_parser":
            return "Baixar defusedxml 0.7.1 do PyPI e instalar no Python deste aplicativo. Requer rede; não envia dados de saúde."
        with self._lock:
            if self._busy or not self._preview or identifier != self._preview_id:
                raise ValueError("Prévia ausente, alterada ou ocupada. Faça nova revisão.")
            p = self._preview
            return f"Importar prévia Apple Saúde: {p.total} itens únicos, {p.already_present} já presentes e {p.conflicts} grupos de treinos conflitantes. Preservar todas as variantes sem escolha automática. Dados locais sem criptografia, incluídos no backup."

    def __call__(self, proposal):
        if proposal.capability != "apple_health" or proposal.action not in {"import_preview", "install_parser"}:
            return ExecutionReceipt(EffectState.FAILED, "Proposta inválida.", {"execution_skipped": True})
        try:
            self._safe()
            if proposal.action == "install_parser":
                def install(cancel):
                    process = subprocess.Popen([sys.executable, "-m", "pip", "install", "--disable-pip-version-check", "--no-input", "--only-binary=:all:", "--index-url", "https://pypi.org/simple", "defusedxml==0.7.1"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                    try:
                        deadline = time.monotonic() + 180
                        while process.poll() is None:
                            if cancel.wait(0.2): raise adapter.ImportCancelled()
                            if time.monotonic() >= deadline: raise TimeoutError()
                        if process.returncode: raise ValueError("Instalação falhou.")
                        importlib.invalidate_caches()
                        if importlib.util.find_spec("defusedxml") is None: raise ValueError("Parser indisponível.")
                        with self._lock:
                            self._state.update(state="completed", message="Parser instalado. Faça a prévia do export local.")
                            self._receipts.append(("Instalação autorizada do parser Apple Saúde", ExecutionReceipt(EffectState.CONFIRMED, "Parser defusedxml instalado.", {"state_verified": True})))
                    finally:
                        if process.poll() is None: process.kill()
                        process.wait()
                self._launch("installing", install)
            else:
                self.proposal_summary("import_preview", proposal.parameters.get("preview_id"))
                def commit(cancel):
                    with self._lock:
                        preview = self._preview
                        self._preview, self._preview_id = None, None
                    try:
                        added = adapter.commit_import(preview, cancel=cancel, progress=self._progress)
                        message = f"Importação concluída: {added} novos itens. Repetidos ignorados; variantes conflitantes preservadas."
                        with self._lock:
                            self._state.update(state="completed", message=message)
                            self._receipts.append(("Importação Apple Saúde autorizada concluída", ExecutionReceipt(EffectState.CONFIRMED, message, {"state_verified": True})))
                    finally:
                        if not preview.close():
                            with self._lock: self._state["message"] += " Não foi possível remover o estágio temporário do sistema."
                self._launch("importing", commit)
        except ValueError as exc:
            return ExecutionReceipt(EffectState.FAILED, str(exc), {"execution_skipped": True})
        return ExecutionReceipt(EffectState.DISPATCHED, "Trabalho autorizado iniciado. A conclusão será mostrada no painel e em recibo separado.", {"job_started": True})

    def cancel(self):
        with self._lock:
            self._cancel.set()
            if not self._busy and self._preview:
                clean = self._preview.close()
                self._preview, self._preview_id = None, None
                self._state.update(state="cancelled", message="Prévia descartada." if clean else "Prévia descartada, mas estágio temporário não foi removido.")

    def drain_audit(self, callback):
        while self._receipts:
            entry = self._receipts[0]
            callback(*entry)
            self._receipts.popleft()

    def history(self, offset=0, item_filter="", conflicts=False):
        self._safe()
        if type(offset) is not int or offset < 0 or not isinstance(item_filter, str) or len(item_filter) > 120 or type(conflicts) is not bool:
            raise ValueError("Filtro inválido.")
        if self.status()["busy"]: raise ValueError("Aguarde ou cancele o trabalho antes de consultar o histórico.")
        counts, conflict_count = adapter.history_summary(self.destination)
        rows = adapter.history_page(self.destination, offset=offset, item_type_filter=item_filter, conflicts_only=conflicts)
        for row in rows:
            row["id"] = adapter._hash(row.pop("xml"))
        return {"counts": counts, "conflicts": conflict_count, "rows": rows, "offset": offset}

    def detail(self, identifier):
        self._safe()
        if not isinstance(identifier, str) or len(identifier) != 64 or any(c not in "0123456789abcdef" for c in identifier):
            raise ValueError("Registro inválido.")
        with closing(adapter._connect(self.destination, readonly=True)) as connection:
            row = connection.execute("SELECT payload FROM health_item WHERE fingerprint=?", (identifier,)).fetchone()
            if row is None: raise ValueError("Registro não encontrado.")
            import json
            return json.loads(row[0])

    def query(self, topic, start, end):
        if topic not in {"Treinos", "Sono", "Passos", "Frequência cardíaca", "Peso", "Água registrada", "Energia ativa"} or not isinstance(start, str) or not isinstance(end, str):
            raise ValueError("Consulta inválida.")
        begin, finish = datetime.fromisoformat(start), datetime.fromisoformat(end)
        if begin.tzinfo is None or finish.tzinfo is None or not 0 < (finish - begin).total_seconds() <= 366 * 86400:
            raise ValueError("Selecione período com fuso de até 366 dias.")
        self._safe()
        def read(cancel):
            service = PersonalHealthService(self.destination)
            try:
                result = service.query(topic, begin, finish, cancel=cancel)
            except sqlite3.OperationalError:
                if cancel.is_set(): raise adapter.ImportCancelled() from None
                raise
            if cancel.is_set(): raise adapter.ImportCancelled()
            with self._lock: self._state.update(state="completed", message="Consulta concluída, sem interpretação médica.", result=service.format_summary(result))
        self._launch("querying", read)

    def close(self):
        with self._lock: self._closed = True
        self.cancel()
        if self._thread: self._thread.join(timeout=2)
        with self._lock:
            if not self._busy and self._preview:
                self._preview.close()
                self._preview, self._preview_id = None, None
