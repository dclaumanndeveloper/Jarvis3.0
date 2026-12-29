"""Long polling leve do canal de conversa Telegram.

Um ciclo por vez, só quando o dono ligou a escuta. O token permanece no worker.
O loop da API drena o resultado; nada é processado no thread de rede.
O offset só avança depois que o lote foi drenado e tratado.
"""

from __future__ import annotations

import threading
import time
from collections import deque

POLL_TIMEOUT = 20
MAX_QUEUE = 20
BACKOFF_S = 15.0


class TelegramConversationPoller:
    """Busca atualizações em segundo plano e entrega lotes ao loop serial da API."""

    def __init__(self, channel, worker, workspace, *, clock=time.time) -> None:
        self._channel = channel
        self._worker = worker
        self._workspace = str(workspace)
        self._clock = clock
        self._lock = threading.Lock()
        self._queue: deque[dict] = deque()
        self._pending_offset = None
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._busy = False
        self._next_ok = 0.0
        self.last_error = ""

    def start(self) -> None:
        if self._thread is not None and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(
            target=self._loop, name="jarvis-telegram-poll", daemon=True
        )
        self._thread.start()

    def close(self) -> None:
        self._stop.set()
        thread = self._thread
        if thread is not None:
            thread.join(timeout=2)
        self._thread = None

    def drain(self) -> list[dict]:
        with self._lock:
            items = list(self._queue)
            self._queue.clear()
            return items

    def queued(self) -> int:
        with self._lock:
            return len(self._queue)

    def commit_offset(self) -> None:
        """Grava o offset só depois do tratamento do lote drenado."""
        offset = None
        with self._lock:
            offset = self._pending_offset
            self._pending_offset = None
        if offset is None:
            return
        self._channel.remember_offset(offset)

    def _loop(self) -> None:
        while not self._stop.is_set():
            try:
                status = self._channel.status()
            except Exception:
                self.last_error = "status_failed"
                self._stop.wait(BACKOFF_S)
                continue
            if not status.get("polling"):
                self._stop.wait(2.0)
                continue
            now = float(self._clock())
            if now < self._next_ok:
                self._stop.wait(min(2.0, self._next_ok - now))
                continue
            if self._busy:
                self._stop.wait(0.5)
                continue
            with self._lock:
                waiting = len(self._queue)
            if waiting >= MAX_QUEUE:
                self._stop.wait(0.5)
                continue
            self._busy = True
            try:
                result = self._worker(
                    {
                        "workspace": self._workspace,
                        "action": "poll_updates",
                        "offset": status.get("update_offset"),
                    }
                )
                updates = result.get("updates") if isinstance(result, dict) else None
                offset = result.get("next_offset") if isinstance(result, dict) else None
                if isinstance(updates, list):
                    with self._lock:
                        room = MAX_QUEUE - len(self._queue)
                        for item in updates[:room]:
                            if isinstance(item, dict):
                                self._queue.append(item)
                        if offset is not None:
                            self._pending_offset = offset
                self.last_error = ""
            except Exception:
                self.last_error = "poll_failed"
                self._next_ok = float(self._clock()) + BACKOFF_S
            finally:
                self._busy = False
