"""Screen time: the focused program's name per day, on only by a reviewed switch, no titles."""

import json
import threading
import time
from datetime import date, timedelta
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from jarvis_core import screen_time
from jarvis_core.backups import LocalBackupService
from jarvis_core.capabilities import CapabilityRegistry, CapabilityState, CapabilityStatus
from jarvis_core.local_api import LocalApiServer
from jarvis_core.projects import ProjectCatalog
from jarvis_core.receipts import EffectState
from jarvis_core.runtime import CoreRuntime
from jarvis_core.screen_time import MAX_APPS, OTHER, ScreenTime, ScreenTimeError, app_name
from jarvis_core.storage import SQLiteRuntimeStore
from regression_helpers import OfflineCase, proposal


def wait_for(condition, seconds=5):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if condition():
            return True
        time.sleep(0.01)
    return False


class Clock:
    """Every reading is five seconds later, so each tick credits exactly five seconds."""

    def __init__(self, step=5.0):
        self.now, self.step, self.lock = 0.0, step, threading.Lock()

    def __call__(self):
        with self.lock:
            self.now += self.step
            return self.now


class Reader:
    def __init__(self, *apps):
        self.apps, self.calls, self.lock = list(apps), 0, threading.Lock()

    def __call__(self):
        with self.lock:
            self.calls += 1
            item = self.apps[min(self.calls - 1, len(self.apps) - 1)]
        if isinstance(item, Exception):
            raise item
        return item


class Base(OfflineCase):
    def setUp(self):
        super().setUp()
        self.day = date(2030, 1, 2)

    def build(self, *apps, idle=lambda: 0.0, **options):
        reader = Reader(*(apps or ("chrome.exe",)))
        options.setdefault("interval", 0.002)
        options.setdefault("clock", Clock())
        service = ScreenTime(
            self.root / "dados", foreground=reader, idle=idle, today=lambda: self.day, **options
        )
        self.addCleanup(service.close)
        service.reader = reader
        return service

    def review(self, service, action="start"):
        return service.prepare(action, {})

    def confirm(self, service, review, action="start"):
        return service(
            proposal("screen_time", action, {k: review[k] for k in ("request_id", "payload_hash")})
        )

    def start(self, service):
        receipt = self.confirm(service, self.review(service))
        self.assertEqual(receipt.state, EffectState.CONFIRMED, receipt.message)
        return receipt

    def audit(self, service):
        out = []
        service.drain_audit(lambda summary, receipt: out.append((summary, receipt)))
        return out

    def stored(self):
        return json.loads((self.root / "dados" / "screen-time.json").read_text())


class NameTests(OfflineCase):
    def test_only_a_program_name_survives_never_a_folder_or_a_title(self):
        self.assertEqual(app_name("C:\\Program Files\\Google\\Chrome\\chrome.exe"), "chrome.exe")
        self.assertEqual(app_name("/usr/bin/code"), "code")
        self.assertEqual(app_name("  Code.exe  "), "Code.exe")
        for bad in (
            "",
            "   ",
            None,
            5,
            "..",
            ".hidden",
            "x" * 100,
            "a\nb",
            "a\x00b",
            "<script>.exe",
            "C:\\dir\\",
            "nome/",
            "a:b",
            "ação ç é".replace(" ", "\n"),
        ):
            self.assertEqual(app_name(bad), OTHER, repr(bad))


class ReviewTests(Base):
    def test_starting_is_reviewed_says_what_is_and_is_not_recorded_and_starts_nothing(self):
        service = self.build()
        review = self.review(service)
        effect = review["preview"]["effect"]
        self.assertIn("qual programa está em foco", effect)
        self.assertIn("Não anota título de janela", effect)
        self.assertIn("Nada é enviado", effect)
        self.assertIn("Não inicia sozinho", effect)
        self.assertEqual(service.reader.calls, 0, "a review never reads the focused program")
        self.assertFalse(service.status()["running"])
        status = service.status()
        self.assertIn("título", status["recorded"]["no"])
        self.assertIn("nome do programa", status["recorded"]["yes"])

    def test_creating_the_service_reads_nothing_and_starts_no_thread(self):
        service = self.build()
        self.assertEqual(service.reader.calls, 0)
        self.assertIsNone(service._thread)
        self.assertFalse((self.root / "dados").exists())

    def test_without_a_reader_it_is_unavailable_and_says_so(self):
        with patch("jarvis_core.screen_time.sys.platform", "linux"):
            service = ScreenTime(self.root / "dados")
        self.addCleanup(service.close)
        self.assertFalse(service.status()["supported"])
        with self.assertRaisesRegex(ScreenTimeError, "só funciona no Windows"):
            service.prepare("start", {})
        with patch("jarvis_core.screen_time.sys.platform", "linux"):
            with self.assertRaises(ScreenTimeError):
                screen_time.windows_foreground()
            with self.assertRaises(ScreenTimeError):
                screen_time.windows_idle_seconds()

    def test_a_review_is_single_use_expires_and_is_capped(self):
        now = [0.0]
        service = self.build(clock=lambda: now[0])
        review = self.review(service)
        now[0] = 301
        self.assertEqual(self.confirm(service, review).state, EffectState.FAILED)
        for _ in range(3):
            self.review(service)
        with self.assertRaisesRegex(ScreenTimeError, "Descarte"):
            self.review(service)
        service.discard()
        fresh = self.review(service)
        self.assertEqual(
            service(
                proposal(
                    "screen_time", "erase", {k: fresh[k] for k in ("request_id", "payload_hash")}
                )
            ).state,
            EffectState.FAILED,
            "a start review cannot be run as an erase",
        )

    def test_extra_fields_and_unknown_actions_are_refused(self):
        service = self.build()
        for action, payload in (
            ("pausar", {}),
            ("start", {"hours": 3}),
            ("start", None),
            ("erase", {"x": 1}),
        ):
            with self.assertRaises(ScreenTimeError, msg=str((action, payload))):
                service.prepare(action, payload)
        self.assertEqual(
            service.prepare("start", {"action": "start", "project_id": "p"})["preview"]["kind"],
            "start",
        )


class RecordingTests(Base):
    def test_confirming_starts_it_and_it_credits_the_focused_program(self):
        service = self.build("chrome.exe")
        receipt = self.start(service)
        self.assertTrue(receipt.evidence["state_verified"])
        self.assertTrue(service.status()["running"])
        self.assertTrue(wait_for(lambda: service.status()["today_total"] >= 15))
        service.stop()
        today = service.status()["today"]
        self.assertEqual(today[0]["app"], "chrome.exe")
        self.assertEqual(today[0]["seconds"] % 5, 0)
        self.assertEqual(service.status()["today_total"], today[0]["seconds"])

    def test_each_program_gets_its_own_seconds_and_a_stored_file_has_names_only(self):
        service = self.build("a.exe", "a.exe", "b.exe", "b.exe", "b.exe", "c.exe")
        self.start(service)
        self.assertTrue(wait_for(lambda: service.reader.calls > 12))
        service.stop()
        stored = self.stored()
        self.assertEqual(set(stored), {"version", "days"})
        apps = stored["days"]["2030-01-02"]
        self.assertTrue({"a.exe", "b.exe", "c.exe"} <= set(apps))
        self.assertTrue(all(type(v) is int and v % 5 == 0 for v in apps.values()))
        self.assertNotIn("title", json.dumps(stored).lower())

    def test_idle_time_and_no_window_are_not_counted(self):
        service = self.build("x.exe", idle=lambda: 500.0)
        self.start(service)
        self.assertTrue(wait_for(lambda: service._clock.now >= 60), "many ticks happened")
        service.stop()
        self.assertEqual(
            service.status()["today_total"], 0, "idle for more than two minutes counts nothing"
        )
        self.assertEqual(service.reader.calls, 1, "when idle the focused program is not even read")
        reader = Reader(None, None, None)
        quiet = ScreenTime(
            self.root / "outro", foreground=reader, idle=lambda: 0.0, interval=0.002, clock=Clock()
        )
        self.addCleanup(quiet.close)
        self.start(quiet)
        self.assertTrue(wait_for(lambda: reader.calls >= 6))
        quiet.stop()
        self.assertEqual(quiet.status()["today_total"], 0, "no focused window counts nothing")

    def test_one_failed_reading_is_skipped_but_repeated_failures_stop_the_registration(self):
        flaky = self.build("a.exe", OSError("segredo interno"), "a.exe", "a.exe")
        self.start(flaky)
        self.assertTrue(wait_for(lambda: flaky.reader.calls >= 5))
        self.assertTrue(flaky.status()["running"])
        flaky.stop()
        self.assertGreater(flaky.status()["today_total"], 0)
        broken_reader = Reader("a.exe", *[OSError("x")] * 20)
        broken = ScreenTime(
            self.root / "quebrado",
            foreground=broken_reader,
            idle=lambda: 0.0,
            interval=0.002,
            clock=Clock(),
            today=lambda: self.day,
        )
        self.addCleanup(broken.close)
        self.start(broken)
        self.assertTrue(wait_for(lambda: not broken.status()["running"]))
        self.assertIn("não foi possível ler", broken.status()["message"])
        self.assertNotIn("segredo", broken.status()["message"])
        self.assertEqual(self.audit(broken)[-1][1].state, EffectState.CONFIRMED)

    def test_the_first_reading_failing_refuses_to_start_instead_of_failing_silently(self):
        service = self.build(OSError("/dev/segredo"))
        receipt = self.confirm(service, self.review(service))
        self.assertEqual(receipt.state, EffectState.FAILED)
        self.assertTrue(receipt.evidence["execution_skipped"])
        self.assertNotIn("segredo", receipt.message)
        self.assertFalse(service.status()["running"])

    def test_a_late_tick_never_credits_more_than_the_cap(self):
        # Every clock reading is an hour later, like after a suspend; the review deadline is off.
        service = self.build("a.exe", clock=Clock(step=3600.0), max_seconds=10**12)
        with patch.object(screen_time, "REVIEW_TTL", 10**12):
            self.start(service)
        self.assertTrue(wait_for(lambda: service.status()["today_total"] >= 45))
        service.stop()
        total = service.status()["today_total"]
        self.assertEqual(total % screen_time.MAX_GAP, 0, "a one-hour gap credits only the cap")
        self.assertLess(total, 3600, "a sleeping computer is not hours of use")

    def test_a_second_start_is_refused_while_it_is_on(self):
        service = self.build()
        self.start(service)
        with self.assertRaisesRegex(ScreenTimeError, "já está ligado"):
            self.review(service)

    def test_it_stops_by_itself_after_the_maximum_time(self):
        service = self.build(max_seconds=40)
        self.start(service)
        self.assertTrue(wait_for(lambda: not service.status()["running"]))
        self.assertIn("parou sozinho", service.status()["message"])
        self.assertTrue(
            (self.root / "dados" / "screen-time.json").exists(), "what was counted is saved"
        )
        self.assertEqual(self.audit(service)[-1][0], "Tempo de tela: registro encerrado")

    def test_a_new_day_starts_a_new_row(self):
        service = self.build()
        self.start(service)
        self.assertTrue(wait_for(lambda: service.status()["today_total"] > 0))
        self.day = date(2030, 1, 3)
        self.assertTrue(
            wait_for(lambda: service.status()["today_total"] > 0 and len(service._days) == 2)
        )
        service.stop()
        self.assertEqual(sorted(self.stored()["days"]), ["2030-01-02", "2030-01-03"])


class StopAndPersistenceTests(Base):
    def test_stopping_is_one_click_saves_and_is_audited(self):
        service = self.build()
        self.start(service)
        self.assertTrue(wait_for(lambda: service.status()["today_total"] > 0))
        self.audit(service)
        result = service.stop()
        self.assertIn("parado e salvo", result["message"])
        self.assertFalse(service.status()["running"])
        self.assertTrue((self.root / "dados" / "screen-time.json").exists())
        done = self.audit(service)
        self.assertEqual(
            (done[0][0], done[0][1].state),
            ("Tempo de tela: parar o registro", EffectState.CONFIRMED),
        )
        self.assertTrue(done[0][1].evidence["state_verified"])
        self.assertIn("não está ligado", service.stop()["message"])

    def test_a_failed_save_on_stop_is_uncertain_not_confirmed(self):
        service = self.build()
        self.start(service)
        self.assertTrue(wait_for(lambda: service.status()["today_total"] > 0))
        with patch("jarvis_core.screen_time.os.replace", side_effect=OSError("disco")):
            service.stop()
        self.assertEqual(self.audit(service)[-1][1].state, EffectState.UNCERTAIN)

    def test_numbers_survive_a_restart_but_the_registration_never_resumes_by_itself(self):
        first = self.build()
        self.start(first)
        self.assertTrue(wait_for(lambda: first.status()["today_total"] >= 10))
        first.stop()
        total = first.status()["today_total"]
        again = self.build("outro.exe")
        self.assertFalse(again.status()["running"])
        self.assertEqual(again.status()["today_total"], total)
        self.assertEqual(again.reader.calls, 0)
        time.sleep(0.05)
        self.assertEqual(again.reader.calls, 0, "nothing samples after a restart")
        self.assertEqual(again.report()["total"], total)

    def test_closing_the_service_stops_and_saves(self):
        service = self.build()
        self.start(service)
        self.assertTrue(wait_for(lambda: service.status()["today_total"] > 0))
        service.close()
        self.assertFalse(service.status()["running"])
        self.assertTrue((self.root / "dados" / "screen-time.json").exists())
        self.assertFalse(service._thread.is_alive())

    def test_old_days_are_pruned_and_an_app_list_is_capped(self):
        service = self.build()
        old = (self.day - timedelta(days=screen_time.KEEP_DAYS + 5)).isoformat()
        service._days = {
            old: {"a.exe": 5},
            "2030-01-01": {f"app{i}.exe": i + 1 for i in range(MAX_APPS + 30)},
        }
        service._write()
        saved = self.stored()["days"]
        self.assertNotIn(old, saved)
        self.assertEqual(len(saved["2030-01-01"]), MAX_APPS)
        self.assertEqual(
            sum(saved["2030-01-01"].values()),
            sum(range(1, MAX_APPS + 31)),
            "nothing is lost, only grouped",
        )
        self.assertIn(OTHER, saved["2030-01-01"])

    def test_report_is_read_only_and_validates_the_day(self):
        service = self.build()
        service._days = {"2030-01-02": {"a.exe": 70, "b.exe": 30}}
        service._write()
        report = service.report("2030-01-02")
        self.assertEqual(
            (report["total"], report["apps"][0]), (100, {"app": "a.exe", "seconds": 70})
        )
        self.assertEqual(service.report("2030-02-02")["total"], 0)
        for bad in ("hoje", "2030-13-45", "../x", 5):
            with self.assertRaises((ScreenTimeError, ValueError), msg=str(bad)):
                service.report(bad)


class StoredFileTests(Base):
    def write(self, data):
        folder = self.root / "dados"
        folder.mkdir(exist_ok=True)
        (folder / "screen-time.json").write_text(
            data if isinstance(data, str) else json.dumps(data)
        )

    def test_a_strict_file_is_read_and_everything_else_is_a_reported_problem(self):
        good = {"version": 1, "days": {"2030-01-02": {"a.exe": 10, OTHER: 5}}}
        self.write(good)
        service = self.build()
        self.assertEqual(service.status()["today_total"], 15)
        self.assertEqual(service.status()["problem"], "")
        bad_files = (
            "não é json",
            {"version": 2, "days": {}},
            {"version": 1},
            {"version": 1, "days": [], "x": 1},
            {"version": 1, "days": {"2030-02-30": {}}},
            {"version": 1, "days": {"hoje": {}}},
            {"version": 1, "days": {"2030-01-02": {"a.exe": -1}}},
            {"version": 1, "days": {"2030-01-02": {"a.exe": True}}},
            {"version": 1, "days": {"2030-01-02": {"a.exe": 1.5}}},
            {"version": 1, "days": {"2030-01-02": {"a.exe": 90_000}}},
            {"version": 1, "days": {"2030-01-02": {"../x": 1}}},
            {"version": 1, "days": {"2030-01-02": {"título da janela\n": 1}}},
        )
        for index, data in enumerate(bad_files):
            self.write(data)
            fresh = self.build()
            status = fresh.status()
            self.assertTrue(status["problem"], f"{index}: {data}")
            self.assertEqual(status["today_total"], 0)

    def test_a_damaged_file_blocks_starting_and_is_never_overwritten_but_can_be_erased_by_review(
        self,
    ):
        self.write("{ danificado")
        service = self.build()
        with self.assertRaisesRegex(ScreenTimeError, "inválido"):
            self.review(service)
        review = self.review(service, "erase")
        self.assertEqual(self.confirm(service, review, "erase").state, EffectState.CONFIRMED)
        self.assertFalse((self.root / "dados" / "screen-time.json").exists())
        self.assertEqual(service.status()["problem"], "")
        self.start(service)

    def test_a_symlink_is_ignored(self):
        folder = self.root / "dados"
        folder.mkdir()
        target = self.root / "alvo.json"
        target.write_text(json.dumps({"version": 1, "days": {"2030-01-02": {"a.exe": 5}}}))
        try:
            (folder / "screen-time.json").symlink_to(target)
        except OSError:
            self.skipTest("links simbólicos indisponíveis")
        self.assertIn("link simbólico", self.build().status()["problem"])

    def test_a_file_over_the_size_limit_is_ignored(self):
        self.write(" " * (screen_time.MAX_FILE + 1))
        self.assertTrue(self.build().status()["problem"])


class EraseTests(Base):
    def seed(self, service):
        service._days = {"2030-01-02": {"a.exe": 60}}
        service._write()

    def test_erasing_is_reviewed_and_removes_the_file_with_a_verified_receipt(self):
        service = self.build()
        self.seed(service)
        review = self.review(service, "erase")
        self.assertIn("não tem desfazer", review["preview"]["effect"])
        self.assertTrue(
            (self.root / "dados" / "screen-time.json").exists(), "a review erases nothing"
        )
        receipt = self.confirm(service, review, "erase")
        self.assertEqual(receipt.state, EffectState.CONFIRMED)
        self.assertTrue(receipt.evidence["state_verified"])
        self.assertFalse((self.root / "dados" / "screen-time.json").exists())
        self.assertEqual(service.status()["today_total"], 0)
        self.assertEqual(
            self.confirm(service, review, "erase").state, EffectState.FAILED, "single use"
        )

    def test_nothing_to_erase_and_erasing_while_on_are_refused(self):
        service = self.build()
        with self.assertRaisesRegex(ScreenTimeError, "Não há registros"):
            self.review(service, "erase")
        self.seed(service)
        self.start(service)
        with self.assertRaisesRegex(ScreenTimeError, "Pare o registro"):
            self.review(service, "erase")

    def test_a_review_made_before_starting_cannot_erase_a_running_registration(self):
        service = self.build()
        self.seed(service)
        review = self.review(service, "erase")
        self.start(service)
        receipt = self.confirm(service, review, "erase")
        self.assertEqual(receipt.state, EffectState.FAILED)
        self.assertTrue((self.root / "dados" / "screen-time.json").exists())

    def test_a_failure_while_deleting_is_uncertain(self):
        service = self.build()
        self.seed(service)
        review = self.review(service, "erase")
        with patch("pathlib.Path.unlink", side_effect=OSError("em uso")):
            receipt = self.confirm(service, review, "erase")
        self.assertEqual(receipt.state, EffectState.UNCERTAIN)
        self.assertNotIn("em uso", receipt.message)


class APITests(Base):
    allow_loopback = True

    def setUp(self):
        super().setUp()
        self.service = self.build("chrome.exe")
        registry = CapabilityRegistry()
        registry.publish(CapabilityStatus("screen_time", CapabilityState.READY))
        self.runtime = CoreRuntime(
            registry, store=SQLiteRuntimeStore(self.root / "runtime.sqlite3")
        )
        self.runtime.register_executor("screen_time", self.service)
        self.projects = ProjectCatalog(self.root / "projetos")
        self.other = self.projects.create("Outro")
        self.server = LocalApiServer(
            self.runtime,
            registry,
            screen_time=self.service,
            backups=LocalBackupService(self.root),
            projects=self.projects,
        )
        self.server.start()
        self.addCleanup(self.server.stop)

    def request(self, path, payload=None, token=True, raw=False):
        body = None
        if payload is not None:
            body = json.dumps(
                payload if raw else {**payload, "project_id": self.root.name}
            ).encode()
        headers = {"Content-Type": "application/json"}
        if token:
            headers["Authorization"] = "Bearer " + self.server.token
        try:
            with urlopen(
                Request(self.server.url + path, data=body, headers=headers), timeout=5
            ) as r:
                return r.status, json.load(r)
        except HTTPError as error:
            with error:
                return error.code, json.load(error)

    def approval(self, action="start"):
        code, review = self.request("/v1/screen_time/preview", {"action": action})
        self.assertEqual(code, 200, review)
        code, approval = self.request(
            "/v1/screen_time/proposals", {k: review[k] for k in ("request_id", "payload_hash")}
        )
        self.assertEqual(code, 201, approval)
        return approval

    def confirm(self, approval):
        return self.request(
            f"/v1/note-proposals/{approval['approval_id']}/confirm", {"token": approval["token"]}
        )

    def test_status_needs_the_token_and_describes_what_is_recorded(self):
        self.assertEqual(self.request("/v1/screen_time", token=False)[0], 401)
        code, status = self.request("/v1/screen_time")
        self.assertEqual((code, status["running"], status["supported"]), (200, False, True))
        self.assertIn("título", status["recorded"]["no"])
        self.assertEqual(self.request("/v1/screen_time/stop", {}, token=False)[0], 401)

    def test_starting_needs_a_confirmation_and_stopping_is_one_click(self):
        approval = self.approval()
        self.assertFalse(self.request("/v1/screen_time")[1]["running"], "nothing before confirming")
        code, receipt = self.confirm(approval)
        self.assertEqual((code, receipt["state"]), (200, "confirmed"))
        self.assertTrue(self.request("/v1/screen_time")[1]["running"])
        code, body = self.request("/v1/screen_time/stop", {})
        self.assertEqual(code, 200)
        self.assertIn("parado", body["message"])
        self.assertFalse(self.request("/v1/screen_time")[1]["running"])

    def test_a_project_switch_revokes_a_pending_approval_but_not_a_running_registration(self):
        approval = self.approval()
        code, _ = self.request("/v1/projects/activate", {"project_id": self.other.id}, raw=True)
        self.assertEqual(code, 200)
        self.assertGreaterEqual(self.confirm(approval)[0], 400)
        self.assertFalse(self.request("/v1/screen_time")[1]["running"])
        self.confirm(self.approval())
        self.request("/v1/projects/activate", {"project_id": self.root.name}, raw=True)
        self.assertTrue(
            self.request("/v1/screen_time")[1]["running"],
            "it belongs to the profile, not a project",
        )

    def test_erase_over_http_is_reviewed(self):
        self.confirm(self.approval())
        self.assertTrue(wait_for(lambda: self.request("/v1/screen_time")[1]["today_total"] > 0))
        self.request("/v1/screen_time/stop", {})
        self.assertGreater(self.request("/v1/screen_time")[1]["today_total"], 0)
        receipt = self.confirm(self.approval("erase"))[1]
        self.assertEqual(receipt["state"], "confirmed")
        self.assertEqual(self.request("/v1/screen_time")[1]["today_total"], 0)

    def test_the_file_is_not_part_of_a_project_backup(self):
        self.confirm(self.approval())
        self.assertTrue(wait_for(lambda: self.request("/v1/screen_time")[1]["today_total"] > 0))
        self.request("/v1/screen_time/stop", {})
        self.assertNotIn("screen-time.json", LocalBackupService._ROOTS)
