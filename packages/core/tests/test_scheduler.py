import json
import unittest
from datetime import datetime, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from jarvis_core.autonomy import Autonomy
from jarvis_core.backups import LocalBackupService
from jarvis_core.capabilities import CapabilityRegistry, CapabilityState, CapabilityStatus
from jarvis_core.local_api import LocalApiServer
from jarvis_core.runtime import CoreRuntime
from jarvis_core.scheduler import GenericScheduler, SchedulerError, next_cron_time, validate_cron


def _api(url: str, token: str, method: str, path: str, body: dict | None = None):
    headers = {"Authorization": f"Bearer {token}"}
    data = None
    if body is not None:
        headers["Content-Type"] = "application/json"
        data = json.dumps(body).encode("utf-8")
    req = Request(f"{url}{path}", method=method, headers=headers, data=data)
    try:
        with urlopen(req, timeout=5) as resp:
            return resp.status, json.loads(resp.read().decode("utf-8"))
    except HTTPError as err:
        return err.code, json.loads(err.read().decode("utf-8"))


class SchedulerTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.workspace = Path(self._tmp.name)
        self.now = 1_764_400_000.0  # 2025-11-29T07:06:40Z
        self.autonomy = Autonomy(self.workspace)
        self.scheduler = GenericScheduler(
            self.workspace,
            autonomy=self.autonomy,
            clock=lambda: self.now,
        )

    def test_cron_validation_and_next_time(self) -> None:
        validate_cron("0 7 * * 1-5")
        validate_cron("*/15 8-18 1,15 * 0,7")
        with self.assertRaises(SchedulerError):
            validate_cron("0 7 * *")
        with self.assertRaises(SchedulerError):
            validate_cron("61 7 * * *")
        with self.assertRaises(SchedulerError):
            validate_cron("0 */0 * * *")

        after = datetime(2026, 11, 29, 6, 45, tzinfo=timezone.utc)
        nxt = next_cron_time("30 7 * * *", after)
        self.assertEqual(nxt, datetime(2026, 11, 29, 7, 30, tzinfo=timezone.utc))

        # interval bounds rejected
        with self.assertRaises(SchedulerError):
            self.scheduler.create_task(
                "curto", "interval", capability="notes", action="create", interval_seconds=10
            )

    def test_once_interval_cron_and_pause_resume(self) -> None:
        executed: list[str] = []

        t_once = self.scheduler.create_task(
            "Lembrete único",
            "once",
            capability="notes",
            action="create",
            run_at=self.now + 30,
        )
        t_int = self.scheduler.create_task(
            "Checagem periódica",
            "interval",
            capability="notes",
            action="create",
            interval_seconds=120,
        )
        t_cron = self.scheduler.create_task(
            "Cron horário",
            "cron",
            capability="notes",
            action="create",
            cron="0 * * * *",
            zone="UTC",
        )

        # Pause interval task before due
        paused = self.scheduler.pause_task(t_int["id"])
        self.assertEqual(paused["state"], "paused")

        # Advance 40s: only t_once is due
        outcomes = self.scheduler.run_due(
            now=self.now + 40, executor=lambda task: executed.append(task["id"])
        )
        self.assertEqual([o["task_id"] for o in outcomes], [t_once["id"]])
        self.assertEqual(executed, [t_once["id"]])

        # Advance 150s: t_int is still paused so skipped; t_cron might be due after next hour
        outcomes2 = self.scheduler.run_due(
            now=self.now + 150, executor=lambda task: executed.append(task["id"])
        )
        self.assertNotIn(t_int["id"], [o["task_id"] for o in outcomes2])

        # Resume t_int and run
        resumed = self.scheduler.resume_task(t_int["id"])
        self.assertEqual(resumed["state"], "active")
        outcomes3 = self.scheduler.run_due(
            now=self.now + 3700, executor=lambda task: executed.append(task["id"])
        )
        run_ids = {o["task_id"] for o in outcomes3}
        self.assertIn(t_int["id"], run_ids)
        self.assertIn(t_cron["id"], run_ids)

        tasks = {t["id"]: t for t in self.scheduler.list_tasks()}
        self.assertEqual(tasks[t_once["id"]]["state"], "completed")
        self.assertGreater(tasks[t_int["id"]]["next_run"], self.now + 3700)

    def test_autonomy_gating_turns_disallowed_into_proposals(self) -> None:
        executed: list[str] = []

        # 1. Level 3 unknown pair
        t_lvl3 = self.scheduler.create_task(
            "Ação desconhecida",
            "once",
            capability="unknown_cap",
            action="danger",
            run_at=self.now + 10,
        )
        # 2. Level 2 disabled group (telegram starts False)
        t_lvl2 = self.scheduler.create_task(
            "Mensagem Telegram",
            "once",
            capability="telegram",
            action="apply",
            sub="send_text",
            run_at=self.now + 10,
        )
        # 3. External origin on Level 1 (always confirms)
        t_ext = self.scheduler.create_task(
            "Nota vinda de fora",
            "once",
            capability="notes",
            action="create",
            origin="external",
            run_at=self.now + 10,
        )

        outcomes = self.scheduler.run_due(
            now=self.now + 20, executor=lambda task: executed.append(task["id"])
        )
        self.assertEqual(executed, [])
        self.assertEqual(len(outcomes), 3)
        by_task = {item["task_id"]: item for item in outcomes}
        self.assertEqual(by_task[t_lvl3["id"]]["status"], "proposed")
        self.assertEqual(by_task[t_lvl3["id"]]["reason"], "level_3")
        self.assertEqual(by_task[t_lvl2["id"]]["reason"], "group_off")
        self.assertEqual(by_task[t_ext["id"]]["reason"], "external_origin")
        self.assertEqual(len(self.scheduler.pending_proposals()), 3)

        # 4. Stopped autonomy blocks even Level 1 user task
        self.autonomy.stop()
        t_l1 = self.scheduler.create_task(
            "Nota após parar",
            "once",
            capability="notes",
            action="create",
            run_at=self.now + 25,
        )
        outcomes2 = self.scheduler.run_due(
            now=self.now + 30, executor=lambda task: executed.append(task["id"])
        )
        self.assertEqual(executed, [])
        self.assertEqual(outcomes2[0]["task_id"], t_l1["id"])
        self.assertEqual(outcomes2[0]["status"], "proposed")
        self.assertEqual(outcomes2[0]["reason"], "stopped")
        self.assertEqual(len(self.scheduler.logs()), 4)

    def test_backup_and_http_routes(self) -> None:
        self.scheduler.create_task(
            "Backup test",
            "interval",
            capability="notes",
            action="create",
            interval_seconds=120,
        )
        backups = LocalBackupService(self.workspace)
        dest = self.workspace / "backup-sched.zip"
        backups.create(dest)
        preview = backups.preview(dest)
        self.assertIn("scheduler.json", preview["files"])

        registry = CapabilityRegistry(["notes", "routines"])
        registry.publish(CapabilityStatus("notes", CapabilityState.READY, "Ok"))
        registry.publish(CapabilityStatus("routines", CapabilityState.READY, "Ok"))
        runtime = CoreRuntime(registry)
        server = LocalApiServer(
            runtime,
            registry,
            backups=backups,
            autonomy=self.autonomy,
        )
        server.start()
        self.addCleanup(server.stop)

        code, snap = _api(server.url, server.token, "GET", "/v1/scheduler")
        self.assertEqual(code, 200)
        self.assertEqual(len(snap["tasks"]), 1)

        code, created = _api(
            server.url,
            server.token,
            "POST",
            "/v1/scheduler/tasks",
            {
                "name": "Via HTTP",
                "kind": "once",
                "capability": "telegram",
                "action": "apply",
                "sub": "send_text",
                "run_at": __import__("time").time() + 3600,
            },
        )
        self.assertEqual(code, 201)
        task_id = created["id"]

        code, paused = _api(
            server.url, server.token, "POST", "/v1/scheduler/pause", {"task_id": task_id}
        )
        self.assertEqual(code, 200)
        self.assertEqual(paused["state"], "paused")

        code, resumed = _api(
            server.url, server.token, "POST", "/v1/scheduler/resume", {"task_id": task_id}
        )
        self.assertEqual(code, 200)
        self.assertEqual(resumed["state"], "active")

        code, ticked = _api(
            server.url, server.token, "POST", "/v1/scheduler/tick", {"now": __import__("time").time() + 7200}
        )
        self.assertEqual(code, 200)
        matched = [item for item in ticked["outcomes"] if item["task_id"] == task_id]
        self.assertEqual(len(matched), 1)
        self.assertEqual(matched[0]["status"], "proposed")

        code, deleted = _api(
            server.url, server.token, "POST", "/v1/scheduler/delete", {"task_id": task_id}
        )
        self.assertEqual(code, 200)
        self.assertEqual(deleted["id"], task_id)


if __name__ == "__main__":
    unittest.main()
