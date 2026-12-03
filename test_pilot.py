import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, call, patch

from pilot import Services, TimingLog, sync, sync_project
from pilot_widget import app


CFG = {"project": "TEST", "issue": "TEST-3", "trackers": {"epic": 1, "task": 2, "subtask": 3},
       "jira_id_fields": {"epic": 25, "task": 26, "subtask": 27}, "key_field": 28,
       "summary_field": 3, "subject_field": 17, "text_fields": {"text1": 29}}


class Fixture:
    jira_url = "https://jira.example.org"
    matches_identity = staticmethod(Services.matches_identity)

    def __init__(self):
        self.items = {11: {"id": 11}, 12: {"id": 12, "name": "Standard task"}}
        self.child = {"id": "30", "key": "TEST-3", "fields": {
            "project": {"key": "TEST"}, "issuetype": {"subtask": True}, "parent": {"id": "20"},
            "summary": "Pilot", "text1": "text", "attachment": [{"id": "50", "filename": "spec.txt"}]}}
        self.epic_id = "10"
        self.fail_upload = False
        self.registry = {}
        self.attachments = {}
        self.writes = []

    def issue(self, key, fields):
        if key == "TEST-3":
            return self.child
        return {"fields": {"project": {"key": "TEST"}, "parent": {"id": self.epic_id}}}

    def task_parent(self, task_id):
        return self.issue(task_id, ["parent", "project"])["fields"]

    def lookup(self, tracker, fid, issue):
        item = {(1, "10"): 11, (2, "20"): 12, (3, "30"): 13}.get((tracker, str(issue)))
        return self.items.get(item)

    def call(self, method, path, **kwargs):
        if method == "POST":
            self.items[13] = {"id": 13, "tracker": {"id": 3}, **kwargs["json"]}
            self.writes.append("create")
            return {"id": 13}
        index = int(path.split("/")[2])
        if method == "GET":
            return self.items[index]
        self.writes.append(path)
        if method == "DELETE":
            del self.attachments[int(path.rsplit("/", 1)[1])]
        else:
            for field in kwargs["json"]["fieldValues"]:
                if field["fieldId"] == 17:
                    self.items[index]["subjects"] = field["values"]
                elif field["fieldId"] == 3:
                    self.items[index]["name"] = field["value"]
                else:
                    values = self.items[index]["customFields"]
                    values[:] = [f for f in values if f["fieldId"] != field["fieldId"]] + [field]

    def upload(self, item, attachment):
        if self.fail_upload:
            raise OSError("Temporary transfer failure")
        self.attachments[51] = {"id": 51, "name": attachment["filename"]}
        self.writes.append("upload")
        return 51

    def files(self, item):
        return self.registry.copy()

    def known_item(self, key):
        return None

    def pages(self, path, key):
        return self.attachments.values()

    def remember(self, item, key, target):
        self.registry[key] = target

    def removed(self, item, key):
        del self.registry[key]


class PilotTests(unittest.TestCase):
    def test_tracker_lookup_uses_bulk_item_queries(self):
        api = Services.__new__(Services)
        api.item_indexes = {}
        api.call = Mock(return_value={"page": 1, "total": 2, "items": [
            {"id": 4, "tracker": {"id": 1}},
            {"id": 5, "tracker": {"id": 1}, "customFields": [{"fieldId": 25, "value": 10}]},
        ]})
        self.assertEqual(api.lookup(1, 25, "10")["id"], 5)
        api.call.assert_called_once_with("GET", "/items/query", params={
            "page": 1, "pageSize": 100, "queryString": "tracker.id IN (1) ORDER BY item.id ASC",
        })

    def test_resumes_previously_reported_item(self):
        self.execute()
        self.api.known_item = Mock(return_value=13)
        lookup = self.api.lookup
        self.api.lookup = Mock(side_effect=lookup)
        self.assertFalse(self.execute()["changes"])
        self.assertNotIn(call(3, 27, 30), self.api.lookup.call_args_list)

    def test_persistent_identity_reuses_item_after_jira_key_change(self):
        self.execute()
        self.api.persistent_identity = True
        self.api.verified_item = Mock(return_value=13)
        self.api.confirm_item = Mock()
        self.api.known_item = Mock(side_effect=AssertionError("Mutable Jira key must not be used"))
        self.api.child["key"] = "TEST-99"
        report = {"run_id": 25, "changes": [], "warnings": []}
        sync(CFG, self.api, self.api, report, child=self.api.child)

        self.api.verified_item.assert_called_once_with(30, 3)
        self.api.confirm_item.assert_called_once_with(30, 3, 13, 25)
        self.assertEqual(report["cb_item"], 13)
        self.assertEqual(report["changes"], ["Updated fields on 13"])

    def test_unsettled_attachment_does_not_repeat_upload(self):
        self.api.persistent_identity = True
        self.api.verified_item = Mock(return_value=None)
        self.api.confirm_item = Mock()

        def guard(action, resource):
            if action == "codebeamer.attachment_upload":
                raise ValueError(f"Unsettled write for {resource}")

        self.api.guard_create = Mock(side_effect=guard)
        report = {"run_id": 25, "changes": [], "warnings": []}
        sync(CFG, self.api, self.api, report, child=self.api.child)
        self.assertEqual(report["cb_item"], 13)
        self.assertNotIn("upload", self.api.writes)
        self.assertEqual(report["warnings"], ["Attachment 50: Unsettled write for jira-file:50/cb-item:13"])

    def test_rate_limited_read_retries_without_replaying_writes(self):
        limited = Mock(status_code=429, headers={"Retry-After": "3"})
        success = Mock(status_code=200, content=b"{}")
        success.json.return_value = {}
        api = Services.__new__(Services)
        api.cb_url = "https://cb.example.org/api/v3"
        api.cb_request_interval = 0
        api.cb = Mock()
        api.cb.request.side_effect = [limited, success]
        with patch("pilot.sleep") as wait:
            self.assertEqual(api.call("GET", "/items/5"), {})
            wait.assert_called_once_with(3)

        api.cb.request.reset_mock()
        api.cb.request.side_effect = [limited, success]
        with self.assertRaisesRegex(ValueError, "429"):
            api.call("POST", "/items/5/attachments")
        self.assertEqual(api.cb.request.call_count, 1)

    def test_project_run_reuses_pilot_item_and_reports_individual_errors(self):
        self.execute()
        self.api.writes.clear()
        self.api.known_item = Mock(return_value=13)
        task = {"id": "20", "key": "TEST-2", "fields": {"issuetype": {"subtask": False}}}
        invalid = {"id": "33", "key": "TEST-4", "fields": {"project": {"key": "TEST"},
                    "issuetype": {"subtask": True}, "text1": {"unexpected": True}}}
        self.api.project_issues = Mock(return_value=[task, self.api.child, invalid])
        self.api.item_indexes = {2: {"20": self.api.items[12]}}
        self.api.prepare_indexes = Mock()
        self.api.begin = Mock(side_effect=[2, 3])
        self.api.finish = Mock()
        report = {"run_id": 1, "changes": [], "warnings": []}

        with TemporaryDirectory() as directory:
            path = Path(directory) / "timings.jsonl"
            with TimingLog(path) as timing:
                sync_project(CFG, self.api, self.api, report, timing=timing)
            events = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]

        boundary = [(e["phase"], e["event"], e["jira_key"]) for e in events
                    if e["phase"] in ("subtask.db_finish", "subtask.console_progress", "subtask.db_begin")]
        self.assertIn(("subtask.db_finish", "finish", "TEST-3"), boundary)
        end_of_first = boundary.index(("subtask.db_finish", "finish", "TEST-3"))
        self.assertEqual(boundary[end_of_first + 1:end_of_first + 5], [
            ("subtask.console_progress", "start", "TEST-4"),
            ("subtask.console_progress", "finish", "TEST-4"),
            ("subtask.db_begin", "start", "TEST-4"),
            ("subtask.db_begin", "finish", "TEST-4"),
        ])
        failure = next(e for e in events if e["phase"] == "subtask.sync" and e.get("jira_key") == "TEST-4"
                       and e["event"] == "finish")
        self.assertEqual(failure["exception_type"], "ValueError")
        self.assertGreaterEqual(failure["elapsed_seconds"], 0)

        self.assertEqual(report["discovered"], {"subtasks": 2, "standard_imported_tasks": 1})
        self.assertEqual(report["summary"], {"processed": 2, "changed": 0, "with_warnings": 0, "failed": 1})
        self.assertEqual(report["items"][0]["cb_item"], 13)
        self.assertIn("requires a text value", report["items"][1]["error"])
        self.assertFalse(self.api.writes)
        self.assertEqual(self.api.finish.call_count, 2)

    def test_project_discovery_reads_all_jira_pages(self):
        api = Services.__new__(Services)
        api.jira_url = "https://jira.example.org"
        api.jira = Mock()
        fields = {"project": {"key": "TEST"}}
        first = Mock(status_code=200)
        first.json.return_value = {"issues": [{"id": "1", "fields": fields}],
                                   "nextPageToken": "next", "isLast": False}
        second = Mock(status_code=200)
        second.json.return_value = {"issues": [{"id": "2", "fields": fields}], "isLast": True}
        api.jira.post.side_effect = [first, second]
        self.assertEqual([issue["id"] for issue in api.project_issues(CFG)], ["1", "2"])
        self.assertEqual(api.jira.post.call_args.kwargs["json"]["nextPageToken"], "next")

    def test_field_metadata_with_typed_tracker_item_references(self):
        definitions = {
            25: {"name": "Jira ID", "valueModel": "IntegerFieldValue"},
            26: {"name": "Jira ID", "valueModel": "IntegerFieldValue"},
            27: {"name": "Jira ID", "valueModel": "IntegerFieldValue"},
            28: {"name": "Jira Key", "valueModel": "UrlFieldValue"},
            29: {"name": "Text", "valueModel": "TextFieldValue"},
            3: {"name": "Summary", "valueModel": "TextFieldValue", "trackerItemField": "name"},
            17: {"name": "Epic", "valueModel": "ChoiceFieldValue<TrackerItemReference>",
                 "trackerItemField": "subjects"},
        }
        api = Mock()
        api.call.side_effect = lambda method, path: definitions[int(path.rsplit("/", 1)[-1])]
        Services.verify_fields(api, CFG)

        definitions[17]["valueModel"] = "ChoiceFieldValue<UserReference>"
        with self.assertRaisesRegex(ValueError, "field 17 in tracker 2"):
            Services.verify_fields(api, CFG)

    def setUp(self):
        self.api = Fixture()

    def execute(self):
        report = {"changes": [], "warnings": []}
        sync(CFG, self.api, self.api, report)
        return report

    def test_create_and_repeat(self):
        self.assertFalse(self.execute()["warnings"])
        self.assertEqual(self.api.items[13]["subjects"][0]["id"], 12)
        self.assertEqual(self.api.items[12]["subjects"][0]["id"], 11)
        self.assertEqual(self.api.items[12]["name"], "Standard task")
        self.api.writes.clear()
        self.assertFalse(self.execute()["changes"])
        self.assertFalse(self.api.writes)

    def test_drift(self):
        self.execute()
        self.api.items[13]["name"] = "Local edit"
        self.execute()
        self.assertEqual(self.api.items[13]["name"], "Pilot")

    def test_pending_parent_and_explicit_empty(self):
        self.execute()
        self.api.epic_id = "99"
        self.assertTrue(self.execute()["warnings"])
        self.assertEqual(self.api.items[12]["subjects"][0]["id"], 11)
        del self.api.child["fields"]["parent"]
        self.assertTrue(self.execute()["warnings"])
        self.assertEqual(self.api.items[13]["subjects"][0]["id"], 12)
        self.api.child["fields"]["parent"] = None
        self.execute()
        self.assertEqual(self.api.items[13]["subjects"], [])

    def test_transfer_failure_retry_and_source_removal(self):
        self.api.fail_upload = True
        self.assertTrue(self.execute()["warnings"])
        self.assertIn(13, self.api.items)
        self.api.fail_upload = False
        self.assertFalse(self.execute()["warnings"])
        self.api.attachments[52] = {"id": 52, "name": "local"}
        self.api.child["fields"]["attachment"] = []
        self.execute()
        self.assertEqual(set(self.api.attachments), {52})

    def test_collision_and_incomplete_inventory(self):
        self.api.attachments[77] = {"id": 77, "name": "spec.txt"}
        self.assertTrue(self.execute()["warnings"])
        self.assertFalse(self.api.registry)
        del self.api.child["fields"]["attachment"]
        self.assertTrue(self.execute()["warnings"])
        self.assertIn(77, self.api.attachments)

    def test_page_boundary(self):
        status = []
        app({}, lambda s, h: status.append(s))
        self.assertEqual(status, ["403 Forbidden"])
