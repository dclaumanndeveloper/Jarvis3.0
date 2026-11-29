"""Motor de workflows em grafo (DAG) com revisão completa e detecção de ciclos (23.4)."""

from __future__ import annotations

import hashlib
import json
import os
import secrets
import time
from collections import deque
from copy import deepcopy
from pathlib import Path
from threading import RLock

FILE_NAME = "dag-workflows.json"
VERSION = 1
MAX_FILE_BYTES = 262_144
MAX_NODES = 20
MAX_RUNS = 40
REVIEW_TTL = 300
MAX_PENDING = 5


class DagWorkflowError(ValueError):
    """Erro de validação estrutural, ciclo, revisão ou execução no grafo DAG."""


def _digest(value: object) -> str:
    raw = json.dumps(value, sort_keys=True, ensure_ascii=False, allow_nan=False)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def validate_dag(nodes: list[dict], edges: list[tuple[str, str] | list[str]]) -> list[str]:
    """Valida nós/arestas, detecta ciclos via Kahn e devolve ordem topológica."""
    if not isinstance(nodes, list) or not 1 <= len(nodes) <= MAX_NODES:
        raise DagWorkflowError(f"Grafo DAG deve ter entre 1 e {MAX_NODES} nós.")
    if not isinstance(edges, list):
        raise DagWorkflowError("Arestas do DAG devem ser uma lista.")

    node_ids: list[str] = []
    seen: set[str] = set()
    for node in nodes:
        if not isinstance(node, dict):
            raise DagWorkflowError("Cada nó do DAG deve ser um objeto.")
        nid = str(node.get("id") or "").strip()
        if not nid or len(nid) > 64 or nid in seen:
            raise DagWorkflowError(f"ID de nó inválido ou duplicado: {nid!r}")
        seen.add(nid)
        node_ids.append(nid)

    adj: dict[str, list[str]] = {nid: [] for nid in node_ids}
    indegree: dict[str, int] = {nid: 0 for nid in node_ids}
    for edge in edges:
        if not isinstance(edge, (list, tuple)) or len(edge) != 2:
            raise DagWorkflowError("Cada aresta deve ser um par [origem, destino].")
        src, dst = str(edge[0]).strip(), str(edge[1]).strip()
        if src not in seen or dst not in seen:
            raise DagWorkflowError(f"Aresta referencia nó inexistente: {src!r} -> {dst!r}")
        if src == dst:
            raise DagWorkflowError("Auto-laço não é permitido em DAG.")
        adj[src].append(dst)
        indegree[dst] += 1

    queue: deque[str] = deque(nid for nid in node_ids if indegree[nid] == 0)
    order: list[str] = []
    while queue:
        cur = queue.popleft()
        order.append(cur)
        for nxt in adj[cur]:
            indegree[nxt] -= 1
            if indegree[nxt] == 0:
                queue.append(nxt)

    if len(order) != len(node_ids):
        raise DagWorkflowError("Ciclo detectado no grafo DAG; apenas grafos acíclicos são aceitos.")
    return order


class DagWorkflowEngine:
    """Exige revisão do grafo inteiro antes de executar nós em ordem topológica."""

    def __init__(
        self,
        data_dir: Path,
        *,
        clock=time.time,
        mono=time.monotonic,
    ) -> None:
        self.data_dir = Path(data_dir)
        if not self.data_dir.is_absolute():
            raise DagWorkflowError("Pasta do motor DAG deve ser absoluta.")
        self.path = self.data_dir / FILE_NAME
        self._clock = clock
        self._mono = mono
        self._lock = RLock()
        self._pending: dict[str, dict] = {}

    def _empty_state(self) -> dict:
        return {"version": VERSION, "runs": []}

    def _read(self) -> dict:
        if self.path.is_symlink():
            raise DagWorkflowError("Arquivo de histórico DAG inválido.")
        if not self.path.exists():
            return self._empty_state()
        try:
            if self.path.stat().st_size > MAX_FILE_BYTES:
                raise DagWorkflowError("Arquivo DAG excede 256 KiB.")
            raw = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError, UnicodeDecodeError) as exc:
            raise DagWorkflowError("Arquivo DAG ilegível.") from exc
        if (
            not isinstance(raw, dict)
            or raw.get("version") != VERSION
            or not isinstance(raw.get("runs"), list)
        ):
            raise DagWorkflowError("Formato de histórico DAG inválido.")
        return raw

    def _write(self, state: dict) -> None:
        encoded = json.dumps(state, ensure_ascii=False, allow_nan=False)
        if len(encoded.encode("utf-8")) > MAX_FILE_BYTES:
            raise DagWorkflowError("Histórico DAG excede 256 KiB.")
        if self.path.is_symlink():
            raise DagWorkflowError("Arquivo de histórico DAG inválido.")
        self.data_dir.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_name(f".{FILE_NAME}.{secrets.token_hex(6)}.tmp")
        try:
            with open(tmp, "x", encoding="utf-8") as stream:
                stream.write(encoded)
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(tmp, self.path)
        finally:
            try:
                tmp.unlink(missing_ok=True)
            except OSError:
                pass

    def _expire(self) -> None:
        now = self._mono()
        self._pending = {k: v for k, v in self._pending.items() if v["expires"] > now}

    def prepare_graph(
        self,
        name: str,
        nodes: list[dict],
        edges: list[tuple[str, str] | list[str]],
    ) -> dict:
        if not isinstance(name, str) or not name.strip() or len(name) > 120:
            raise DagWorkflowError("Nome do workflow DAG deve ter entre 1 e 120 caracteres.")
        order = validate_dag(nodes, edges)
        norm_edges = [[str(e[0]).strip(), str(e[1]).strip()] for e in edges]
        clean_nodes = deepcopy(nodes)
        request = {
            "name": name.strip(),
            "nodes": clean_nodes,
            "edges": norm_edges,
            "topo_order": order,
        }
        with self._lock:
            self._expire()
            if len(self._pending) >= MAX_PENDING:
                raise DagWorkflowError("Muitas revisões DAG pendentes.")
            req_id = secrets.token_hex(16)
            sig = _digest({"id": req_id, "request": request})
            self._pending[req_id] = {
                "request": request,
                "hash": sig,
                "expires": self._mono() + REVIEW_TTL,
            }
            return {
                "request_id": req_id,
                "payload_hash": sig,
                "topo_order": order,
                "expires_in": REVIEW_TTL,
                "preview": {
                    "name": name.strip(),
                    "nodes": clean_nodes,
                    "edges": norm_edges,
                    "topo_order": order,
                    "requires_confirmation": True,
                },
            }

    def confirm_and_run(
        self,
        request_id: str,
        payload_hash: str,
        *,
        node_runner=None,
    ) -> dict:
        if not isinstance(request_id, str) or not isinstance(payload_hash, str):
            raise DagWorkflowError("Token de confirmação DAG inválido.")
        with self._lock:
            self._expire()
            entry = self._pending.get(request_id)
            if entry is None or not secrets.compare_digest(entry["hash"], payload_hash):
                raise DagWorkflowError("Revisão DAG expirada, inválida ou já consumida.")
            self._pending.pop(request_id, None)
            req = entry["request"]
            by_id = {str(n["id"]).strip(): n for n in req["nodes"]}

            results: dict[str, object] = {}
            node_states: dict[str, str] = {}
            overall_status = "completed"
            error_msg = ""

            for idx, nid in enumerate(req["topo_order"]):
                node = by_id[nid]
                try:
                    out = (
                        node_runner(deepcopy(node), deepcopy(results))
                        if node_runner is not None
                        else {"node": nid, "status": "ok"}
                    )
                    results[nid] = out
                    node_states[nid] = "completed"
                except Exception as exc:  # noqa: BLE001
                    node_states[nid] = "failed"
                    overall_status = "halted"
                    error_msg = str(exc)[:300]
                    for skipped in req["topo_order"][idx + 1 :]:
                        node_states[skipped] = "skipped"
                    break

            run_record = {
                "run_id": secrets.token_hex(12),
                "name": req["name"],
                "topo_order": list(req["topo_order"]),
                "status": overall_status,
                "node_states": node_states,
                "results": results,
                "error": error_msg,
                "at": float(self._clock()),
            }
            state = self._read()
            state["runs"].append(run_record)
            if len(state["runs"]) > MAX_RUNS:
                state["runs"] = state["runs"][-MAX_RUNS:]
            self._write(state)
            return deepcopy(run_record)

    def history(self) -> list[dict]:
        with self._lock:
            return deepcopy(list(reversed(self._read()["runs"])))
