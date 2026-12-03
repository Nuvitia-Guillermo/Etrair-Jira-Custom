import unittest
from unittest.mock import Mock

from import_scope import ImportScope
from pilot import discover_scope


def issue(issue_id, *, parent=None, subtask=True, type_id="1001", project_id="17"):
    return {"id": issue_id, "key": f"DEMO-{issue_id}", "fields": {
        "project": {"key": "DEMO", "id": project_id},
        "issuetype": {"id": type_id, "subtask": subtask},
        "parent": parent,
    }}


class ImportScopeTests(unittest.TestCase):
    def test_selects_types_within_a_parent_task_scope(self):
        scope = ImportScope.from_config({"import_scope": {"jira_project_id": 17,
            "subtask_type_ids": ["1001"], "parent": {"kind": "task", "jira_issue_id": "20"}}})
        items = [issue("1", parent={"id": "20"}), issue("2", parent={"id": "21"}),
                 issue("3", parent={"id": "20"}, type_id="1002"), issue("4", subtask=False)]
        task_parent = Mock()
        matching, undetermined = scope.select(items, project_key="DEMO", task_parent=task_parent)
        self.assertEqual((matching, undetermined), ([items[0]], 0))
        task_parent.assert_not_called()

    def test_epic_scope_distinguishes_unreadable_parent_information(self):
        scope = ImportScope.from_config({"import_scope": {"parent": {"kind": "epic", "jira_issue_id": "90"}}})
        items = [issue("1", parent={"id": "20"}), issue("2", parent={"id": "21"}),
                 issue("3", parent={"id": "22"}), issue("4")]
        parents = {"20": {"project": {"key": "DEMO"}, "parent": {"id": "90"}},
                   "21": {"project": {"key": "DEMO"}, "parent": None},
                   "22": {"project": {"key": "DEMO"}}}
        matching, undetermined = scope.select(items, project_key="DEMO", task_parent=parents.__getitem__)
        self.assertEqual((matching, undetermined), ([items[0]], 2))

    def test_saved_project_id_mismatch_fails_discovery(self):
        scope = ImportScope.from_config({"import_scope": {"jira_project_id": 17}})
        with self.assertRaisesRegex(ValueError, "saved Jira project ID"):
            scope.select([issue("1", project_id="18")], project_key="DEMO", task_parent=Mock())

    def test_narrow_scope_leaves_unrelated_standard_tasks_out_of_reconciliation(self):
        config = {"project": "DEMO", "trackers": {"task": 2},
                  "import_scope": {"parent": {"kind": "task", "jira_issue_id": "20"}}}
        task = issue("20", subtask=False)
        unrelated = issue("21", subtask=False)
        selected = issue("1", parent={"id": "20"})
        api = Mock()
        api.project_issues.return_value = [task, unrelated, selected, issue("2", parent={"id": "21"})]
        api.item_indexes = {2: {"20": {"id": 16}, "21": {"id": 17}}}
        self.assertEqual(discover_scope(config, api), ([selected], api.item_indexes[2], [task], 0))

    def test_invalid_scope_cannot_widen_import(self):
        for invalid in (None, {"parent": {}}, {"subtask_type_ids": [False]}, {"wrong_key": []}):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                ImportScope.from_config({"import_scope": invalid})
