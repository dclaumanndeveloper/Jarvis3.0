"""Phase 15.3: Google calendar list, deleting one occurrence or a series, incremental sync."""

from copy import deepcopy
from urllib.parse import parse_qs, urlsplit

from jarvis_core import calendar_sync
from jarvis_core.calendar_providers import BASES, event, execute, request, scopes
from jarvis_core.capabilities import CapabilityRegistry
from jarvis_core.external_calendars import ExternalCalendars
from regression_helpers import OfflineCase, proposal
from test_calendar_providers import FakeCalendarHTTP, connection, raw_event
from test_external_calendars import FakeCalendarWorker, FakeOAuth, FakeVault

QUERY = {"start": "2030-01-01T00:00:00Z", "end": "2030-01-08T00:00:00Z"}


def google_item(identifier, start="2030-01-02T09:00:00Z", **extra):
    item = raw_event("google", identifier)
    item["start"], item["end"] = {"dateTime": start}, {"dateTime": start[:11] + "23:00:00Z"}
    item.update(extra)
    return item


def outlook_item(identifier, start="2030-01-02T09:00:00", **extra):
    item = raw_event("outlook", identifier)
    item["start"] = {"dateTime": start, "timeZone": "UTC"}
    item["end"] = {"dateTime": start[:11] + "23:00:00", "timeZone": "UTC"}
    item.update(extra)
    return item


class SyncHTTP(FakeCalendarHTTP):
    """Scripted provider: pages for a full read, then changes for a token."""

    def __init__(self, provider):
        super().__init__(provider)
        self.pages, self.changes, self.expired = [], {}, False
        self.calendar_list, self.list_code = [], 200

    def __call__(self, method, url, **parameters):
        query = parse_qs(urlsplit(url).query)
        if url.startswith(calendar_sync.GOOGLE_CALENDAR_LIST + "?"):
            self.calls.append((method, url, deepcopy(parameters)))
            return self.list_code, {"items": deepcopy(self.calendar_list)}
        if (
            self.provider == "google"
            and url.startswith(BASES["google"] + "?")
            and "showDeleted" in query
        ):
            self.calls.append((method, url, deepcopy(parameters)))
            return self._google(query)
        if url.startswith(calendar_sync.OUTLOOK_DELTA + "?"):
            self.calls.append((method, url, deepcopy(parameters)))
            return self._outlook(query)
        return super().__call__(method, url, **parameters)

    def _google(self, query):
        if "syncToken" in query:
            self.assertion(
                not {"timeMin", "timeMax", "orderBy"} & set(query), "token requests carry no window"
            )
            if self.expired:
                return 410, {}
            return 200, {
                "items": deepcopy(self.changes.get(query["syncToken"][0], [])),
                "nextSyncToken": "t2",
            }
        index = int(query.get("pageToken", ["0"])[0])
        response = {"items": deepcopy(self.pages[index])}
        if index + 1 < len(self.pages):
            response["nextPageToken"] = str(index + 1)
        else:
            response["nextSyncToken"] = "t1"
        return 200, response

    def _outlook(self, query):
        base = "https://evil.example/never-followed"
        if "$deltatoken" in query:
            if self.expired:
                return 400, {}
            return 200, {
                "value": deepcopy(self.changes.get(query["$deltatoken"][0], [])),
                "@odata.deltaLink": base + "?$deltatoken=d2",
            }
        index = int(query.get("$skiptoken", ["0"])[0])
        response = {"value": deepcopy(self.pages[index])}
        if index + 1 < len(self.pages):
            response["@odata.nextLink"] = f"{base}?$skiptoken={index + 1}"
        else:
            response["@odata.deltaLink"] = base + "?$deltatoken=d1"
        return 200, response

    @staticmethod
    def assertion(condition, message):
        if not condition:
            raise AssertionError(message)


def operation(provider, action, **extra):
    return {
        "kind": "operation",
        "provider": provider,
        "connection": connection(provider),
        "action": action,
        **extra,
    }


class ProviderTests(OfflineCase):
    def test_google_scope_adds_only_the_read_only_calendar_list(self):
        for writable in (True, False):
            granted = scopes("google", writable).split()
            self.assertIn("https://www.googleapis.com/auth/calendar.calendarlist.readonly", granted)
            self.assertTrue(
                granted[-1].startswith("https://www.googleapis.com/auth/calendar.events")
            )

    def test_google_calendar_list_is_normalised_and_a_missing_grant_asks_to_reconnect(self):
        http = SyncHTTP("google")
        http.calendar_list = [
            {
                "id": "primary@example.invalid",
                "summary": "Eu",
                "primary": True,
                "accessRole": "owner",
            },
            {"id": "equipe@group.calendar.google.com", "summary": "Equipe", "accessRole": "reader"},
            {
                "id": "casa@group.calendar.google.com",
                "summary": "Casa",
                "summaryOverride": "Família",
                "accessRole": "writer",
            },
        ]
        result = execute(operation("google", "calendars"), http)
        self.assertEqual(
            [(item["name"], item["default"], item["can_edit"]) for item in result["calendars"]],
            [("Eu", True, True), ("Equipe", False, False), ("Família", False, True)],
        )
        http.list_code = 403
        with self.assertRaisesRegex(ValueError, "Reconecte"):
            execute(operation("google", "calendars"), http)

    def test_the_new_urls_are_on_the_fixed_hosts_only(self):
        for url in (
            "https://www.googleapis.com/calendar/v3/users/me/calendarList/../../x?y=1",
            "https://evil.example/calendar/v3/users/me/calendarList?maxResults=1",
            "https://graph.microsoft.com/v1.0/me/calendarView/deltaX?a=1",
        ):
            with self.subTest(url=url), self.assertRaises(ValueError):
                request("GET", url)

    def test_google_full_sync_pages_and_then_only_changes(self):
        http = SyncHTTP("google")
        http.pages = [[google_item("a")], [google_item("b", "2030-01-03T09:00:00Z")]]
        full = execute(operation("google", "sync", query=QUERY), http)
        self.assertTrue(full["full"])
        self.assertFalse(full["partial"])
        self.assertEqual(full["sync_token"], "t1")
        self.assertEqual([item["id"] for item in full["changes"]], ["a", "b"])
        http.changes["t1"] = [google_item("a", summary="Mudou"), {"id": "b", "status": "cancelled"}]
        delta = execute(operation("google", "sync", query=QUERY, sync_token="t1"), http)
        self.assertFalse(delta["full"])
        self.assertEqual(
            [(c["id"], c["removed"]) for c in delta["changes"]], [("a", False), ("b", True)]
        )
        http.expired = True
        self.assertTrue(
            execute(operation("google", "sync", query=QUERY, sync_token="t2"), http)["expired"]
        )

    def test_outlook_delta_keeps_only_the_token_value_from_links(self):
        http = SyncHTTP("outlook")
        http.pages = [[outlook_item("x")], [outlook_item("y")]]
        full = execute(operation("outlook", "sync", query=QUERY), http)
        self.assertEqual(full["sync_token"], "d1")
        urls = [call[1] for call in http.calls]
        self.assertTrue(
            all(url.startswith(calendar_sync.OUTLOOK_DELTA + "?") for url in urls), urls
        )
        self.assertFalse(any("evil.example" in url for url in urls))
        http.changes["d1"] = [{"id": "x", "@removed": {"reason": "deleted"}}]
        delta = execute(operation("outlook", "sync", query=QUERY, sync_token="d1"), http)
        self.assertEqual(delta["changes"], [{"id": "x", "removed": True, "event": None}])

    def test_too_many_pages_returns_partial_without_a_token(self):
        http = SyncHTTP("google")
        http.pages = [[google_item(f"e{i}")] for i in range(calendar_sync.MAX_PAGES["google"] + 1)]
        result = execute(operation("google", "sync", query=QUERY), http)
        self.assertTrue(result["partial"])
        self.assertIsNone(result["sync_token"])

    def test_apply_counts_changes_inside_the_window(self):
        mirror = {}
        first = event("google", google_item("a"))
        counts = calendar_sync.apply(mirror, [{"id": "a", "removed": False, "event": first}], QUERY)
        self.assertEqual(counts, {"added": 1, "updated": 0, "removed": 0})
        moved = event("google", google_item("a", "2031-01-01T09:00:00Z"))
        counts = calendar_sync.apply(mirror, [{"id": "a", "removed": False, "event": moved}], QUERY)
        self.assertEqual(counts["removed"], 1, "an event moved out of the window leaves the copy")
        self.assertEqual(mirror, {})

    def test_deleting_one_occurrence_needs_series_editable_and_the_series_needs_master_editable(
        self,
    ):
        http = FakeCalendarHTTP("google")
        original = event("google", http.raw)
        for scope, flag in (("occurrence", "series_editable"), ("series", "master_editable")):
            with self.subTest(scope=scope):
                refused = {**original, "editable": False, flag: False}
                with self.assertRaises(ValueError):
                    execute(operation("google", "delete", original=refused, scope=scope), http)
        self.assertIsNotNone(http.raw, "nothing was deleted")


class ServiceTests(OfflineCase):
    def setUp(self):
        super().setUp()
        self.vault, self.worker = FakeVault(), FakeCalendarWorker()
        self.worker.http = {provider: SyncHTTP(provider) for provider in ("google", "outlook")}
        self.service = ExternalCalendars(
            self.root,
            CapabilityRegistry(),
            vault=self.vault,
            worker=self.worker,
            oauth_factory=FakeOAuth,
        )
        self.addCleanup(self.service.close)

    def perform(self, action, provider="google", **parameters):
        review = self.service.prepare(provider, action, parameters)
        sealed = {key: review[key] for key in ("request_id", "payload_hash")}
        receipt = self.service(proposal(self.service.capability(sealed), "apply", sealed))
        self.assertEqual(receipt.state.value, "dispatched")
        self.join(self.service)
        return review

    def restore(self, provider="google", writable=False):
        self.vault.items[provider] = connection(provider, writable)
        self.perform("restore", provider)

    def period(self):
        return {
            "zone": "UTC",
            "start": "2030-01-01T00:00",
            "end": "2030-01-08T00:00",
            "fold": 0,
            "end_fold": 0,
        }

    def test_a_read_only_account_syncs_fully_then_incrementally_and_the_token_stays_in_the_core(
        self,
    ):
        self.restore()
        http = self.worker.http["google"]
        http.pages = [[google_item("a"), google_item("b", "2030-01-03T09:00:00Z")]]
        first = self.perform("sync", **self.period())
        self.assertFalse(first["preview"]["incremental"])
        snapshot = self.service.status()["accounts"]["google"]["snapshot"]
        self.assertEqual([item["id"] for item in snapshot["events"]], ["a", "b"])
        self.assertEqual(snapshot["sync"]["added"], 2)
        self.assertTrue(snapshot["sync"]["resumable"])
        http.changes["t1"] = [
            {"id": "a", "status": "cancelled"},
            google_item("c", "2030-01-04T09:00:00Z"),
        ]
        second = self.perform("sync", **self.period())
        self.assertTrue(second["preview"]["incremental"])
        self.assertNotIn("t1", repr(second), "the provider cursor never reaches the interface")
        snapshot = self.service.status()["accounts"]["google"]["snapshot"]
        self.assertEqual([item["id"] for item in snapshot["events"]], ["b", "c"])
        self.assertEqual((snapshot["sync"]["added"], snapshot["sync"]["removed"]), (1, 1))
        self.assertNotIn("t2", repr(self.service.status()))
        self.assertIn("incremental verificada", self.service.status()["message"])
        # Phase 16.2: only an incremental sync feeds event rules, with what it changed.
        changes = self.service.rule_items()
        self.assertEqual(
            sorted((item["id"], item["title"]) for item in changes),
            [
                ("calendar:google:a", "Calendário: evento removido"),
                ("calendar:google:c", "Calendário: evento novo"),
            ],
        )
        self.assertTrue(all(item["kind"] == "calendar_change" for item in changes))

    def test_an_expired_token_clears_the_copy_and_the_next_sync_is_full(self):
        self.restore()
        http = self.worker.http["google"]
        http.pages = [[google_item("a")]]
        self.perform("sync", **self.period())
        http.expired = True
        self.perform("sync", **self.period())
        self.assertIn("expirou", self.service.status()["message"])
        self.assertIsNone(self.service.status()["accounts"]["google"]["snapshot"])
        http.expired = False
        self.assertFalse(self.perform("sync", **self.period())["preview"]["incremental"])

    def test_sync_refuses_a_secondary_calendar_and_a_new_window_starts_over(self):
        self.restore()
        with self.assertRaisesRegex(ValueError, "calendário principal"):
            self.service.prepare(
                "google", "sync", {**self.period(), "calendar": "equipe@group.calendar.google.com"}
            )
        self.worker.http["google"].pages = [[google_item("a")]]
        self.perform("sync", **self.period())
        other = {**self.period(), "end": "2030-01-05T00:00"}
        self.assertFalse(self.service.prepare("google", "sync", other)["preview"]["incremental"])

    def test_google_calendar_list_feeds_the_calendar_choice(self):
        self.restore(writable=True)
        self.worker.http["google"].calendar_list = [
            {"id": "equipe@group.calendar.google.com", "summary": "Equipe", "accessRole": "writer"},
            {
                "id": "feriados@group.calendar.google.com",
                "summary": "Feriados",
                "accessRole": "reader",
            },
        ]
        self.perform("calendars")
        catalog = self.service.status()["accounts"]["google"]["catalog"]
        self.assertEqual([item["name"] for item in catalog["calendars"]], ["Equipe", "Feriados"])
        review = self.service.prepare(
            "google",
            "create",
            {
                **self.period(),
                "title": "x",
                "body": "",
                "location": "",
                "start": "2030-01-02T09:00",
                "end": "2030-01-02T10:00",
                "calendar": "equipe@group.calendar.google.com",
            },
        )
        self.assertEqual(review["preview"]["calendar"]["name"], "Equipe")
        with self.assertRaisesRegex(ValueError, "sem permissão"):
            self.service.prepare(
                "google",
                "create",
                {
                    **self.period(),
                    "title": "x",
                    "body": "",
                    "location": "",
                    "start": "2030-01-02T09:00",
                    "end": "2030-01-02T10:00",
                    "calendar": "feriados@group.calendar.google.com",
                },
            )

    def test_an_occurrence_can_be_reviewed_for_deletion_with_its_own_scope(self):
        self.restore(writable=True)
        http = self.worker.http["outlook"]
        self.vault.items["outlook"] = connection("outlook", True)
        self.perform("restore", "outlook")
        http.raw = outlook_item("occ-1", type="occurrence", seriesMasterId="master-1")
        self.perform("list", "outlook", **self.period())
        snapshot = self.service.status()["accounts"]["outlook"]["snapshot"]
        (item,) = snapshot["events"]
        self.assertTrue(item["series_editable"])
        review = self.service.prepare(
            "outlook", "delete", {"event_id": "occ-1", "snapshot_id": snapshot["snapshot_id"]}
        )
        self.assertEqual(review["preview"]["scope"], "occurrence")
        sealed = {key: review[key] for key in ("request_id", "payload_hash")}
        self.assertIn("SOMENTE esta ocorrência", self.service.summary(sealed))
