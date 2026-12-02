import unittest
from unittest.mock import Mock

from pilot import Services, sync
from pilot_widget import app


CFG = {"project": "TEST", "issue": "TEST-3", "trackers": {"epic": 1, "task": 2, "subtask": 3},
       "jira_id_fields": {"epic": 25, "task": 26, "subtask": 27}, "key_field": 28,
       "summary_field": 3, "subject_field": 17, "text_fields": {"text1": 29}}


class Fixture:
    jira_url = "https://jira.example.org"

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

    def lookup(self, tracker, fid, issue):
        item = {(1, "10"): 11, (2, "20"): 12, (3, "30"): 13}.get((tracker, str(issue)))
        return self.items.get(item)

    def call(self, method, path, **kwargs):
        if method == "POST":
            self.items[13] = {"id": 13, **kwargs["json"]}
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

    def pages(self, path, key):
        return self.attachments.values()

    def remember(self, item, key, target):
        self.registry[key] = target

    def removed(self, item, key):
        del self.registry[key]


class PilotTests(unittest.TestCase):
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
