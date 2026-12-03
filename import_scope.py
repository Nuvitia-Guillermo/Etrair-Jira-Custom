"""Select the Jira subtasks covered by a saved project-wide rule."""
from dataclasses import dataclass


def jira_id(value, field):
    if type(value) not in (int, str):
        raise ValueError(f"{field} must be a positive numeric Jira ID")
    value = str(value)
    if not value.isascii() or not value.isdecimal() or value.startswith("0"):
        raise ValueError(f"{field} must be a positive numeric Jira ID")
    return value


@dataclass(frozen=True)
class ImportScope:
    project_id: str | None = None
    type_ids: tuple[str, ...] = ()
    parent_kind: str | None = None
    parent_id: str | None = None

    @classmethod
    def from_config(cls, config):
        scope = config.get("import_scope", {})
        if not isinstance(scope, dict) or set(scope) - {"jira_project_id", "subtask_type_ids", "parent"}:
            raise ValueError("Invalid import_scope configuration")
        project_id = jira_id(scope["jira_project_id"], "jira_project_id") if "jira_project_id" in scope else None
        types = scope.get("subtask_type_ids", [])
        if not isinstance(types, list):
            raise ValueError("subtask_type_ids must be a list")
        types = tuple(jira_id(value, "subtask_type_ids") for value in types)
        if len(set(types)) != len(types):
            raise ValueError("Duplicate subtask type IDs")
        if "parent" not in scope:
            return cls(project_id, types)
        parent = scope["parent"]
        if not isinstance(parent, dict) or set(parent) != {"kind", "jira_issue_id"}:
            raise ValueError("Parent scope requires kind and jira_issue_id")
        if parent["kind"] not in ("task", "epic"):
            raise ValueError("Parent scope kind must be task or epic")
        return cls(project_id, types, parent["kind"], jira_id(parent["jira_issue_id"], "parent.jira_issue_id"))

    @property
    def restricted(self):
        return bool(self.type_ids or self.parent_id)

    def select(self, issues, *, project_key, task_parent):
        matched = []
        undetermined = 0
        for issue in issues:
            fields = issue["fields"]
            if self.project_id is not None and str(fields["project"].get("id")) != self.project_id:
                raise ValueError("Jira search results do not match the saved Jira project ID")
            issue_type = fields["issuetype"]
            if not issue_type["subtask"]:
                continue
            if self.type_ids:
                type_id = jira_id(issue_type.get("id"), "Jira subtask issue type")
                if type_id not in self.type_ids:
                    continue
            if self.parent_kind is not None:
                parent = fields.get("parent")
                if not parent or "id" not in parent:
                    undetermined += 1
                    continue
                task_id = str(parent["id"])
                if self.parent_kind == "task" and task_id != self.parent_id:
                    continue
                if self.parent_kind == "epic":
                    task = task_parent(task_id)
                    if "parent" not in task or "project" not in task:
                        undetermined += 1
                        continue
                    if task["project"]["key"] != project_key:
                        continue
                    epic = task["parent"]
                    if epic is None:
                        continue
                    if "id" not in epic:
                        undetermined += 1
                        continue
                    if str(epic["id"]) != self.parent_id:
                        continue
            matched.append(issue)
        return matched, undetermined
