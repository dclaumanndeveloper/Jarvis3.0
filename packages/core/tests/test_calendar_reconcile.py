"""Read-only reconciliation and reviewed transfers between ExternalCalendars and LocalAgenda."""

import json
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from jarvis_core.agenda import LocalAgenda, wall_stamp
from jarvis_core.backups import LocalBackupService
from jarvis_core.calendar_reconcile import reconcile_events
from jarvis_core.capabilities import CapabilityRegistry, CapabilityState, CapabilityStatus
from jarvis_core.external_calendars import ExternalCalendars
from jarvis_core.local_api import LocalApiServer
from jarvis_core.productivity import ProductivityHub
from jarvis_core.runtime import CoreRuntime
from jarvis_core.storage import SQLiteRuntimeStore
from jarvis_core.tasks import LocalTaskExecutor
from regression_helpers import OfflineCase, proposal
from test_calendar_providers import FakeCalendarHTTP, connection, raw_event
from test_external_calendars import FakeCalendarWorker, FakeOAuth, FakeVault, form

QUERY = {"start": "2030-01-01T00:00:00Z", "end": "2030-01-02T00:00:00Z"}
NOW = wall_stamp("2030-01-01T11:00", "UTC")


def local_item(
    identifier,
    message,
    local_time,
    *,
    status="scheduled",
    weekdays=None,
):
    due = wall_stamp(local_time, "UTC")
    return {
        "id": identifier,
        "spec": {
            "message": message,
            "local": local_time,
            "zone": "UTC",
            "fold": 0,
            "weekdays": list(weekdays or []),
        },
        "due": due,
        "due_iso": local_time + "Z" if len(local_time) == 19 else local_time + ":00Z",
        "status": status,
        "revision": 1,
        "history": [],
    }


def remote_item(identifier, title, start, end):
    return {
        "id": identifier,
        "title": title,
        "body": "",
        "location": "",
        "start": start,
        "end": end,
        "editable": True,
        "reason": "",
    }


class PureReconcileTests(OfflineCase):
    def test_classifies_matched_conflicts_remote_only_and_local_only(self):
        remotes = [
            remote_item(
                "r-match", "  Daily   Standup ", "2030-01-01T12:00:00Z", "2030-01-01T12:30:00Z"
            ),
            remote_item(
                "r-time", "Revisar orçamento", "2030-01-01T14:00:00Z", "2030-01-01T15:00:00Z"
            ),
            remote_item(
                "r-title", "Consulta médica", "2030-01-01T16:00:00Z", "2030-01-01T16:30:00Z"
            ),
            remote_item(
                "r-future", "Palestra nova", "2030-01-01T18:00:00Z", "2030-01-01T19:00:00Z"
            ),
            remote_item("r-past", "Passado", "2030-01-01T08:00:00Z", "2030-01-01T09:00:00Z"),
            remote_item("r-allday", "Feriado", "2030-01-01", "2030-01-02"),
        ]
        locals_list = [
            local_item("l1", "daily standup", "2030-01-01T12:00:30"),
            local_item("l2", "Revisar orçamento", "2030-01-01T15:30:00"),
            local_item("l3", "Dentista", "2030-01-01T16:00:10"),
            local_item("l4", "Beber água", "2030-01-01T20:00:00", weekdays=[1]),
            local_item("l5", "Cancelado", "2030-01-01T21:00:00", status="cancelled"),
            local_item("l6", "Fora da janela", "2030-01-03T10:00:00"),
        ]
        report = reconcile_events(remotes, locals_list, QUERY, now=NOW, writable=True)
        self.assertEqual(
            report["counts"],
            {"matched": 1, "conflicts": 2, "remote_only": 3, "local_only": 1},
        )
        self.assertEqual(report["matched"][0]["remote"]["id"], "r-match")
        kinds = {c["kind"]: c for c in report["conflicts"]}
        self.assertEqual(kinds["horario_diferente"]["remote"]["id"], "r-time")
        self.assertEqual(kinds["titulo_diferente"]["remote"]["id"], "r-title")
        self.assertIn("sobrescrito", kinds["horario_diferente"]["reason"])

        by_remote = {entry["remote"]["id"]: entry for entry in report["remote_only"]}
        self.assertTrue(by_remote["r-future"]["can_import"])
        self.assertEqual(
            by_remote["r-future"]["suggested_local"],
            {
                "message": "Palestra nova",
                "local": "2030-01-01T18:00:00",
                "zone": "UTC",
                "fold": 0,
                "weekdays": [],
            },
        )
        self.assertFalse(by_remote["r-past"]["can_import"])
        self.assertFalse(by_remote["r-allday"]["can_import"])

        local_entry = report["local_only"][0]
        self.assertTrue(local_entry["can_export"])
        self.assertTrue(local_entry["recurring"])
        self.assertEqual(local_entry["suggested_spec"]["start"], "2030-01-01T20:00:00")
        self.assertEqual(local_entry["suggested_spec"]["end"], "2030-01-01T21:00:00")

    def test_readonly_account_or_secondary_blocks_suggested_export(self):
        locals_list = [local_item("l1", "Enviar relatório", "2030-01-01T19:00:00")]
        ro_account = reconcile_events([], locals_list, QUERY, now=NOW, writable=False)
        self.assertFalse(ro_account["local_only"][0]["can_export"])
        self.assertIsNone(ro_account["local_only"][0]["suggested_spec"])
        ro_sec = reconcile_events(
            [],
            locals_list,
            QUERY,
            now=NOW,
            writable=True,
            calendar={"id": "sec", "name": "Equipe", "can_edit": False},
        )
        self.assertFalse(ro_sec["local_only"][0]["can_export"])
        rw_sec = reconcile_events(
            [],
            locals_list,
            QUERY,
            now=NOW,
            writable=True,
            calendar={"id": "sec", "name": "Equipe", "can_edit": True},
        )
        self.assertTrue(rw_sec["local_only"][0]["can_export"])


class ReconcileServiceAndAPITests(OfflineCase):
    allow_loopback = True

    def setUp(self):
        super().setUp()
        self.registry = CapabilityRegistry()
        self.registry.publish(CapabilityStatus("agenda", CapabilityState.READY))
        self.vault, self.worker = FakeVault(), FakeCalendarWorker()
        self.calendars = ExternalCalendars(
            self.root,
            self.registry,
            vault=self.vault,
            worker=self.worker,
            oauth_factory=FakeOAuth,
        )
        self.addCleanup(self.calendars.close)
        self.now = [wall_stamp("2030-01-01T08:00", "UTC")]
        self.inbox = ProductivityHub(self.root, LocalTaskExecutor(self.root / "tasks"))
        self.agenda = LocalAgenda(self.root, self.inbox, clock=lambda: self.now[0])
        self.runtime = CoreRuntime(
            self.registry, store=SQLiteRuntimeStore(self.root / "runtime.sqlite3")
        )
        self.runtime.register_executor("agenda", self.agenda)
        for cap in ("calendar_accounts", "google_calendar", "outlook_calendar"):
            self.runtime.register_executor(cap, self.calendars)
        self.server = LocalApiServer(
            self.runtime,
            self.registry,
            agenda=self.agenda,
            calendars=self.calendars,
            backups=LocalBackupService(self.root),
        )
        self.server.start()
        self.addCleanup(self.server.stop)

    def req(self, method, path, payload=None, *, token=None, project=None):
        project = project if project is not None else self.root.name
        if method == "GET" and "?" not in path:
            path += f"?project_id={project}"
        body = None if payload is None else json.dumps({**payload, "project_id": project}).encode()
        headers = {
            "Authorization": "Bearer " + (self.server.token if token is None else token),
            "Content-Type": "application/json",
        }
        req = Request(self.server.url + path, data=body, headers=headers, method=method)
        try:
            with urlopen(req, timeout=3) as resp:
                return resp.status, json.load(resp)
        except HTTPError as err:
            with err:
                return err.code, json.load(err)

    def confirm(self, approval):
        return self.req(
            "POST",
            f"/v1/note-proposals/{approval['approval_id']}/confirm",
            {"token": approval["token"]},
        )

    def restore_and_list(
        self, provider="google", *, start="2030-01-01T00:00", end="2030-01-01T23:00"
    ):
        self.vault.items[provider] = connection(provider, True)
        for action, params in (
            ("restore", {}),
            ("list", {**form(), "zone": "UTC", "start": start, "end": end}),
        ):
            code, rev = self.req(
                "POST", "/v1/calendars/preview", {"provider": provider, "action": action, **params}
            )
            self.assertEqual(code, 200, rev)
            code, app = self.req(
                "POST",
                "/v1/calendars/proposals",
                {"request_id": rev["request_id"], "payload_hash": rev["payload_hash"]},
            )
            self.assertEqual(code, 201, app)
            self.assertEqual(self.confirm(app)[1]["state"], "dispatched")
            self.join(self.calendars)
        state = self.req("GET", "/v1/calendars")[1]
        return state["accounts"][provider]["snapshot"]["snapshot_id"]

    def test_reconcile_route_auth_project_unavailable_and_corrupt_agenda(self):
        snap_id = self.restore_and_list()
        base = (
            f"/v1/calendars/reconcile?project_id={self.root.name}"
            f"&provider=google&snapshot_id={snap_id}"
        )
        self.assertEqual(self.req("GET", base, token="wrong")[0], 401)
        wrong_proj = (
            f"/v1/calendars/reconcile?project_id=other&provider=google&snapshot_id={snap_id}"
        )
        self.assertEqual(self.req("GET", wrong_proj)[0], 409)
        self.assertEqual(
            self.req("GET", base.replace(snap_id, "expired"))[0],
            422,
        )
        self.agenda.path.write_text("corrompido", encoding="utf-8")
        self.assertEqual(self.req("GET", base)[0], 422)
        self.assertEqual(self.agenda.path.read_text(encoding="utf-8"), "corrompido")

        no_agenda = LocalApiServer(
            self.runtime,
            self.registry,
            calendars=self.calendars,
            backups=LocalBackupService(self.root),
        )
        no_agenda.start()
        self.addCleanup(no_agenda.stop)
        req = Request(
            no_agenda.url + base,
            headers={"Authorization": "Bearer " + no_agenda.token},
        )
        with self.assertRaises(HTTPError) as ctx:
            urlopen(req, timeout=3)
        ctx.exception.close()
        self.assertEqual(ctx.exception.code, 503)

    def test_reconcile_is_readonly_and_supports_reviewed_import_and_export(self):
        self.worker.http["google"] = FakeCalendarHTTP("google")
        self.worker.http["google"].raw = raw_event("google", "g-ext")
        self.worker.http["google"].raw["summary"] = "Evento Remoto Novo"
        self.worker.http["google"].raw["start"] = {"dateTime": "2030-01-01T14:00:00Z"}
        self.worker.http["google"].raw["end"] = {"dateTime": "2030-01-01T15:00:00Z"}

        # Add a local-only item via reviewed LocalAgenda flow
        rev_local = self.agenda.prepare(
            "create",
            {
                "spec": {
                    "message": "Tarefa Local Isolada",
                    "local": "2030-01-01T17:00:00",
                    "zone": "UTC",
                    "fold": 0,
                    "weekdays": [],
                }
            },
        )
        self.assertEqual(
            self.agenda(
                proposal(
                    "agenda",
                    "apply",
                    {"draft_id": rev_local["draft_id"], "draft_hash": rev_local["draft_hash"]},
                )
            ).state.value,
            "confirmed",
        )

        snap_id = self.restore_and_list("google")
        worker_calls_before = len(self.worker.calls)
        agenda_before = self.agenda.path.read_text(encoding="utf-8")
        cal_before = self.calendars.path.read_text(encoding="utf-8")

        url = (
            f"/v1/calendars/reconcile?project_id={self.root.name}"
            f"&provider=google&snapshot_id={snap_id}"
        )
        code, report = self.req("GET", url)
        self.assertEqual(code, 200, report)
        self.assertTrue(report["read_only"])
        self.assertEqual(
            report["counts"],
            {"matched": 0, "conflicts": 0, "remote_only": 1, "local_only": 1},
        )
        # Strictly read-only: no network/worker calls or disk mutations
        self.assertEqual(len(self.worker.calls), worker_calls_before)
        self.assertEqual(self.agenda.path.read_text(encoding="utf-8"), agenda_before)
        self.assertEqual(self.calendars.path.read_text(encoding="utf-8"), cal_before)

        # Reviewed import of remote_only into LocalAgenda
        suggested_local = report["remote_only"][0]["suggested_local"]
        code, agenda_rev = self.req(
            "POST",
            "/v1/agenda/preview",
            {"action": "create", "parameters": {"spec": suggested_local}},
        )
        self.assertEqual(code, 200, agenda_rev)
        code, agenda_app = self.req("POST", "/v1/agenda/proposals", agenda_rev)
        self.assertEqual(code, 201, agenda_app)
        self.assertEqual(self.confirm(agenda_app)[0], 200)

        code, after_import = self.req("GET", url)
        self.assertEqual(code, 200)
        self.assertEqual(
            after_import["counts"],
            {"matched": 1, "conflicts": 0, "remote_only": 0, "local_only": 1},
        )

        # Reviewed export of local_only to ExternalCalendars (mock returns created on list)
        suggested_spec = after_import["local_only"][0]["suggested_spec"]
        exported_raw = raw_event("google", "g-exported")
        exported_raw["summary"] = suggested_spec["title"]
        exported_raw["start"] = {"dateTime": suggested_spec["start"] + "Z"}
        exported_raw["end"] = {"dateTime": suggested_spec["end"] + "Z"}
        code, cal_rev = self.req(
            "POST",
            "/v1/calendars/preview",
            {"provider": "google", "action": "create", **suggested_spec},
        )
        self.assertEqual(code, 200, cal_rev)
        code, cal_app = self.req(
            "POST",
            "/v1/calendars/proposals",
            {"request_id": cal_rev["request_id"], "payload_hash": cal_rev["payload_hash"]},
        )
        self.assertEqual(code, 201, cal_app)
        self.assertEqual(self.confirm(cal_app)[1]["state"], "dispatched")
        self.join(self.calendars)
        self.assertEqual(self.calendars.status()["operations"][-1]["state"], "confirmed")

    def test_conflicts_never_overwrite_either_side(self):
        self.worker.http["google"] = FakeCalendarHTTP("google")
        self.worker.http["google"].raw = raw_event("google", "g-conf")
        self.worker.http["google"].raw["summary"] = "Reunião conflitante"
        self.worker.http["google"].raw["start"] = {"dateTime": "2030-01-01T13:00:00Z"}
        self.worker.http["google"].raw["end"] = {"dateTime": "2030-01-01T14:00:00Z"}

        rev_local = self.agenda.prepare(
            "create",
            {
                "spec": {
                    "message": "Reunião conflitante",
                    "local": "2030-01-01T16:00:00",
                    "zone": "UTC",
                    "fold": 0,
                    "weekdays": [],
                }
            },
        )
        self.agenda(
            proposal(
                "agenda",
                "apply",
                {"draft_id": rev_local["draft_id"], "draft_hash": rev_local["draft_hash"]},
            )
        )
        snap_id = self.restore_and_list("google")
        agenda_before = self.agenda.path.read_text(encoding="utf-8")
        remote_before = dict(self.worker.http["google"].raw)
        url = (
            f"/v1/calendars/reconcile?project_id={self.root.name}"
            f"&provider=google&snapshot_id={snap_id}"
        )
        code, report = self.req("GET", url)
        self.assertEqual(code, 200, report)
        self.assertEqual(report["counts"]["conflicts"], 1)
        self.assertEqual(report["conflicts"][0]["kind"], "horario_diferente")
        self.assertEqual(self.agenda.path.read_text(encoding="utf-8"), agenda_before)
        self.assertEqual(self.worker.http["google"].raw, remote_before)
