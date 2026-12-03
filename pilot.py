"""Synchronize Jira sub-tasks with their standard-imported Codebeamer parents."""
import argparse
from base64 import b64encode
from contextlib import contextmanager
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re
import sys
from time import monotonic, sleep
from urllib.parse import quote, urlsplit

from import_scope import ImportScope
from sync_audit import AuditJournal, AuditUnavailable, NO_AUDIT

MAX_ATTACHMENT_BYTES = 25 * 1024 * 1024


class TimingLog:
    def __init__(self, path=None):
        self.path = path
        self.stream = None
        self.error = None

    def __enter__(self):
        if self.path is not None:
            try:
                self.path.parent.mkdir(exist_ok=True)
                self.stream = self.path.open("w", encoding="utf-8")
            except OSError:
                self.error = "Unable to open the timing log"
        return self

    def __exit__(self, *exc):
        if self.stream is not None:
            try:
                self.stream.close()
            except OSError:
                self.error = "Unable to close the timing log"

    def write(self, phase, event, details):
        if self.error is not None:
            return
        entry = {"timestamp_utc": datetime.now(timezone.utc).isoformat(),
                 "phase": phase, "event": event, **details}
        try:
            print(json.dumps(entry), file=self.stream, flush=True)
        except OSError:
            self.error = "Unable to write the timing log"

    @contextmanager
    def measure(self, phase, **details):
        if self.stream is None or self.error is not None:
            yield details
            return
        self.write(phase, "start", details)
        started = monotonic()
        try:
            yield details
        except BaseException as exc:
            details["exception_type"] = type(exc).__name__
            raise
        finally:
            details["elapsed_seconds"] = round(monotonic() - started, 6)
            self.write(phase, "finish", details)


NO_TIMING = TimingLog()


def use_windows_trust_store():
    if os.name == "nt":
        import truststore

        truststore.inject_into_ssl()


def utf8_basic_auth(username, password):
    encoded = b64encode(f"{username}:{password}".encode("utf-8")).decode("ascii")

    def authenticate(request):
        request.headers["Authorization"] = f"Basic {encoded}"
        return request

    return authenticate


def endpoint(value):
    parts = urlsplit(value)
    if parts.scheme != "https" or not parts.hostname or parts.username or parts.password or parts.query or parts.fragment:
        raise ValueError("Configure an HTTPS service URL without credentials or query parameters")
    return value.rstrip("/")


class Services:
    timing = NO_TIMING
    audit = NO_AUDIT

    def __init__(self, cfg):
        import requests

        self.jira_url = endpoint(cfg["jira_url"])
        self.cb_url = endpoint(cfg["cb_url"]) + "/api/v3"
        self.jira = requests.Session()
        self.cb = requests.Session()
        self.jira.auth = (os.environ["ETRAIR_JIRA_USER"], os.environ["ETRAIR_JIRA_TOKEN"])
        self.cb.auth = utf8_basic_auth(os.environ["ETRAIR_CB_USER"], os.environ["ETRAIR_CB_PASSWORD"])
        self.cb_request_interval = 0
        self.next_cb_request = 0
        self.item_indexes = {}
        self.task_fields = {}

    def issue(self, key, fields):
        with self.timing.measure("jira.issue", method="GET") as timing:
            with self.audit.record("jira.issue", service="jira", method="GET", resource=str(key)) as audit:
                response = self.jira.get(self.jira_url + "/rest/api/3/issue/" + quote(str(key), safe=""),
                                         params={"fields": ",".join(fields)}, timeout=(10, 60),
                                         allow_redirects=False)
                timing["status"] = audit["status"] = response.status_code
                self.require_success(response)
                return response.json()

    def project_issues(self, cfg):
        project = cfg["project"]
        if not re.fullmatch(r"[A-Z][A-Z0-9_]*", project):
            raise ValueError("Invalid Jira project key for a project-wide search")
        query = {
            "jql": f'project = "{project}" ORDER BY key ASC',
            "fields": ["project", "issuetype", "parent", "summary", "attachment", *cfg.get("text_fields", {})],
            "maxResults": 50,
        }
        issues = {}
        tokens = set()
        while True:
            with self.timing.measure("jira.search", method="POST") as timing:
                with self.audit.record("jira.search", service="jira", method="POST", resource=project) as audit:
                    response = self.jira.post(self.jira_url + "/rest/api/3/search/jql", json=query,
                                              timeout=(10, 60), allow_redirects=False)
                    timing["status"] = audit["status"] = response.status_code
                    self.require_success(response)
                    page = response.json()
            for issue in page["issues"]:
                identity = int(issue["id"])
                fields = issue["fields"]
                if identity in issues or fields["project"]["key"] != project:
                    raise ValueError("Jira search returned a duplicate or out-of-scope issue")
                issues[identity] = issue
            token = page.get("nextPageToken")
            if not token:
                if page.get("isLast") is False:
                    raise ValueError("Jira search ended before the last page")
                return list(issues.values())
            if token in tokens or page.get("isLast") is True:
                raise ValueError("Jira search returned inconsistent pagination")
            tokens.add(token)
            query["nextPageToken"] = token

    @staticmethod
    def require_success(response):
        response.raise_for_status()
        if not 200 <= response.status_code < 300:
            raise ValueError(f"Unexpected HTTP response {response.status_code}")

    def call(self, method, path, *, action="codebeamer.request", audit_resource=None, **kwargs):
        mutating = method in {"POST", "PUT", "PATCH", "DELETE"}
        for attempt in range(3):
            if self.cb_request_interval:
                delay = self.next_cb_request - monotonic()
                if delay > 0:
                    with self.timing.measure("codebeamer.pacing"):
                        sleep(delay)
            with self.timing.measure("codebeamer.request", method=method, attempt=attempt + 1) as timing:
                with self.audit.record(action, service="codebeamer", method=method,
                                       resource=audit_resource or path, mutating=mutating) as audit:
                    if self.cb_request_interval:
                        self.next_cb_request = monotonic() + self.cb_request_interval
                    response = self.cb.request(method, self.cb_url + path, timeout=(10, 120),
                                               allow_redirects=False, **kwargs)
                    timing["status"] = audit["status"] = response.status_code
                    if 200 <= response.status_code < 300:
                        return response.json() if response.content else None
            if response.status_code != 429 or method != "GET" or attempt == 2:
                break
            retry_after = response.headers.get("Retry-After")
            delay = int(retry_after) if retry_after and retry_after.isascii() and retry_after.isdecimal() else 2 ** (attempt + 1)
            if delay > 30:
                break
            with self.timing.measure("codebeamer.retry_wait", status=429):
                with self.audit.record("codebeamer.retry_wait", service="codebeamer", method=method,
                                       resource=path):
                    sleep(max(1, delay))
        self.require_success(response)

    def pages(self, path, records, **filters):
        seen = set()
        page = 1
        while True:
            result = self.call("GET", path, params={"page": page, "pageSize": 100, **filters})
            if isinstance(result, list):
                if page != 1:
                    raise ValueError("Inconsistent pagination")
                yield from result
                return
            batch = result[records]
            if result["page"] != page:
                raise ValueError("Unexpected Codebeamer page")
            for row in batch:
                if row["id"] in seen:
                    raise ValueError("Codebeamer results changed during pagination")
                seen.add(row["id"])
                yield row
            if len(seen) == result["total"]:
                return
            if not batch or len(seen) > result["total"]:
                raise ValueError("Incomplete Codebeamer result set")
            page += 1

    def lookup(self, tracker, field_id, jira_id):
        if tracker in self.item_indexes:
            return self.item_indexes[tracker].get(str(jira_id))
        matches = []
        for item in self.tracker_items(tracker):
            if self.matches_identity(item, tracker, field_id, jira_id):
                matches.append(item)
        if len(matches) > 1:
            raise ValueError(f"Multiple Codebeamer items match Jira ID {jira_id}")
        return matches[0] if matches else None

    def tracker_items(self, tracker):
        query = f"tracker.id IN ({int(tracker)}) ORDER BY item.id ASC"
        return self.pages("/items/query", "items", queryString=query)

    def prepare_indexes(self, cfg):
        for role, tracker in cfg["trackers"].items():
            field_id = cfg["jira_id_fields"][role]
            index = {}
            for item in self.tracker_items(tracker):
                if item["tracker"]["id"] != tracker:
                    raise ValueError("Unexpected tracker membership during project inventory")
                for field in item.get("customFields") or []:
                    if field["fieldId"] == field_id and field.get("value") is not None:
                        identity = str(field["value"])
                        if identity in index:
                            raise ValueError(f"Multiple items in tracker {tracker} match Jira ID {identity}")
                        index[identity] = item
            self.item_indexes[tracker] = index

    def task_parent(self, task_id):
        if task_id not in self.task_fields:
            self.task_fields[task_id] = self.issue(task_id, ["parent", "project"])["fields"]
        return self.task_fields[task_id]

    @staticmethod
    def matches_identity(item, tracker, field_id, jira_id):
        if item["tracker"]["id"] != tracker:
            raise ValueError("Unexpected tracker membership during lookup")
        return any(f["fieldId"] == field_id and str(f.get("value")) == str(jira_id)
                   for f in item.get("customFields") or [])

    def verify_fields(self, cfg):
        expected = {}
        for role in ("epic", "task", "subtask"):
            tracker = cfg["trackers"][role]
            expected[tracker] = {
                cfg["jira_id_fields"][role]: ("IntegerFieldValue", None, "Jira ID"),
            }
            if role != "epic":
                expected[tracker][cfg["subject_field"]] = ("ChoiceFieldValue", "subjects", None)
        subtask = expected[cfg["trackers"]["subtask"]]
        subtask[cfg["key_field"]] = ("UrlFieldValue", None, "Jira Key")
        subtask[cfg["summary_field"]] = ("TextFieldValue", "name", None)
        for field_id in cfg.get("text_fields", {}).values():
            subtask[field_id] = ("TextFieldValue", None, None)
        for tracker, fields in expected.items():
            for field_id, (model, property_name, label) in fields.items():
                definition = self.call("GET", f"/trackers/{tracker}/fields/{field_id}")
                valid_models = (model, "ChoiceFieldValue<TrackerItemReference>") if property_name == "subjects" else (model,)
                if (definition.get("valueModel") not in valid_models
                        or definition.get("trackerItemField") != property_name
                        or (label and definition["name"].casefold() != label.casefold())):
                    raise ValueError(
                        f"Unexpected definition for field {field_id} in tracker {tracker}: "
                        f"{definition.get('name')!r}, valueModel={definition.get('valueModel')!r}, "
                        f"trackerItemField={definition.get('trackerItemField')!r}"
                    )

    def upload(self, item, attachment):
        source = str(int(attachment["id"]))
        size = attachment["size"]
        if not 0 <= size <= MAX_ATTACHMENT_BYTES:
            raise ValueError("Attachment exceeds the 25 MiB pilot transfer limit")
        filename = attachment["filename"]
        if not filename or any(c in filename for c in "/\\\r\n\x00"):
            raise ValueError("Invalid Jira attachment filename")
        with self.timing.measure("jira.attachment_download", method="GET", expected_bytes=size) as timing:
            with self.audit.record("jira.attachment_download", service="jira", method="GET",
                                   resource=source) as audit:
                with self.jira.get(self.jira_url + "/rest/api/3/attachment/content/" + source,
                                   params={"redirect": "false"}, stream=True, timeout=(10, 120),
                                   allow_redirects=False) as response:
                    timing["status"] = audit["status"] = response.status_code
                    self.require_success(response)
                    content = bytearray()
                    for chunk in response.iter_content(chunk_size=65536):
                        if len(content) + len(chunk) > size:
                            raise ValueError("Attachment response exceeds declared Jira size")
                        content.extend(chunk)
                    timing["received_bytes"] = len(content)
        if len(content) != size:
            raise ValueError("Attachment byte count does not match Jira metadata")
        files = {"attachments": (filename, bytes(content), attachment.get("mimeType") or "application/octet-stream")}
        result = self.call("POST", f"/items/{item}/attachments", action="codebeamer.attachment_upload",
                           audit_resource=f"jira-file:{source}/cb-item:{item}", files=files)
        uploaded = result["attachments"] if isinstance(result, dict) else result
        if len(uploaded) != 1:
            raise ValueError("Expected one uploaded attachment in the Codebeamer response")
        return int(uploaded[0]["id"])


def field(fid, kind, value):
    return {"fieldId": fid, "type": kind, "value": value}


def reconcile_subject(api, item, parent_id, cfg, report):
    current = [v["id"] for v in item.get("subjects") or []]
    desired = [] if parent_id is None else [parent_id]
    if current == desired:
        return
    if len(current) > 1:
        raise ValueError("Multiple current subjects require review before replacing the managed link")
    references = [{"id": x, "type": "TrackerItemReference"} for x in desired]
    api.call("PUT", f"/items/{item['id']}/fields", action="codebeamer.parent_link", json={"fieldValues": [{
        "fieldId": cfg["subject_field"], "type": "ChoiceFieldValue",
        "values": references}]})
    item["subjects"] = references
    report["changes"].append(f"Updated parent link on {item['id']}")


def reconcile_task(api, task, task_id, cfg, report):
    jira_task = api.task_parent(task_id)
    if jira_task["project"]["key"] != cfg["project"] or "parent" not in jira_task:
        report["warnings"].append(f"Task parent information unavailable for Jira ID {task_id}")
        return
    if jira_task["parent"] is None:
        reconcile_subject(api, task, None, cfg, report)
        return
    epic_id = jira_task["parent"]["id"]
    epic = api.lookup(cfg["trackers"]["epic"], cfg["jira_id_fields"]["epic"], epic_id)
    if epic is None:
        report["warnings"].append(f"Pending standard import of Jira Epic {epic_id}")
        return
    reconcile_subject(api, task, epic["id"], cfg, report)


def reconcile_files(api, state, item, attachments, report, *, jira_key=None):
    if not isinstance(attachments, list):
        raise ValueError("Attachment inventory unavailable")
    sources = {str(int(a["id"])): a for a in attachments}
    if len(sources) != len(attachments):
        raise ValueError("Duplicate Jira attachment IDs in source inventory")
    owned = state.files(item)
    if jira_key is not None and owned.keys() - sources.keys():
        # Confirm removals against the issue endpoint before deleting any Codebeamer file.
        current = api.issue(jira_key, ["attachment"])["fields"]["attachment"]
        if not isinstance(current, list):
            raise ValueError("Current Jira attachment inventory unavailable")
        attachments = current
        sources = {str(int(a["id"])): a for a in attachments}
        if len(sources) != len(attachments):
            raise ValueError("Duplicate Jira attachment IDs in current inventory")
    if not sources and not owned:
        return
    path = f"/items/{item}/attachments"
    existing = {v["id"]: v for v in api.pages(path, "attachments")}
    names = {v["name"] for v in existing.values()}
    persistent_identity = getattr(state, "persistent_identity", False)
    for key, attachment in sources.items():
        try:
            if owned.get(key) in existing:
                continue
            if persistent_identity:
                state.guard_create("codebeamer.attachment_upload", f"jira-file:{key}/cb-item:{item}")
            if attachment["filename"] in names:
                raise ValueError("A file with this name exists without a matching ownership record")
            target = api.upload(item, attachment)
            if persistent_identity:
                state.remember(item, key, target, run_id=report.get("project_run_id", report["run_id"]))
            else:
                state.remember(item, key, target)
            names.add(attachment["filename"])
            report["changes"].append(f"Imported Jira attachment {key}")
        except AuditUnavailable:
            raise
        except Exception as exc:
            report["warnings"].append(f"Attachment {key}: {exc}")
    for key in owned.keys() - sources.keys():
        try:
            target = owned[key]
            if target in existing:
                api.call("DELETE", f"{path}/{target}", action="codebeamer.attachment_remove")
            state.removed(item, key)
            report["changes"].append(f"Removed imported attachment {key}")
        except AuditUnavailable:
            raise
        except Exception as exc:
            report["warnings"].append(f"Attachment {key} removal: {exc}")


def sync(cfg, api, state, report, *, child=None, reconcile_task_link=True):
    trackers = cfg["trackers"]
    ids = cfg["jira_id_fields"]
    text_fields = cfg.get("text_fields", {})
    if child is None:
        child = api.issue(cfg["issue"], ["project", "issuetype", "parent", "summary", "attachment", *text_fields])
    fields = child["fields"]
    if fields["project"]["key"] != cfg["project"] or not fields["issuetype"]["subtask"]:
        raise ValueError("Selected issue is outside the configured sub-task scope")
    issue_id = int(child["id"])
    key = child["key"]
    report["jira_key"] = key
    desired = [field(ids["subtask"], "IntegerFieldValue", issue_id),
               field(cfg["key_field"], "UrlFieldValue", f"[{key}|{api.jira_url}/browse/{quote(key)}]")]
    for source, target in text_fields.items():
        value = fields[source]
        if value is not None and not isinstance(value, str):
            raise ValueError(f"{source} requires a text value")
        desired.append(field(target, "TextFieldValue", value))

    persistent_identity = getattr(state, "persistent_identity", False)
    tracker = trackers["subtask"]
    known_id = state.verified_item(issue_id, tracker) if persistent_identity else state.known_item(key)
    if known_id is None:
        item = api.lookup(trackers["subtask"], ids["subtask"], issue_id)
    else:
        item = api.call("GET", f"/items/{known_id}")
        if not api.matches_identity(item, trackers["subtask"], ids["subtask"], issue_id):
            raise ValueError(f"Previously synchronized item {known_id} no longer matches Jira ID {issue_id}")
    if item is None:
        audit_resource = f"jira-issue:{issue_id}/cb-tracker:{tracker}"
        if persistent_identity:
            state.guard_create("codebeamer.subtask_create", audit_resource)
        item = api.call("POST", f"/trackers/{tracker}/items", action="codebeamer.subtask_create",
                        audit_resource=audit_resource,
                        json={"name": fields["summary"], "customFields": desired})
        report["cb_item"] = item["id"]
        report["changes"].append(f"Created sub-task {item['id']}")
        item = api.call("GET", f"/items/{item['id']}")
        if not api.matches_identity(item, trackers["subtask"], ids["subtask"], issue_id):
            raise ValueError(f"Created item {item['id']} does not expose the expected Jira ID")
    else:
        stored = {f["fieldId"]: f.get("value") for f in item.get("customFields", [])}
        changed = [f for f in desired if stored.get(f["fieldId"]) != f["value"]]
        if item["name"] != fields["summary"]:
            changed.append(field(cfg["summary_field"], "TextFieldValue", fields["summary"]))
        if changed:
            api.call("PUT", f"/items/{item['id']}/fields", action="codebeamer.subtask_update",
                     json={"fieldValues": changed})
            report["changes"].append(f"Updated fields on {item['id']}")
    report["cb_item"] = item["id"]
    if persistent_identity:
        state.confirm_item(issue_id, tracker, item["id"], report.get("project_run_id", report["run_id"]))
    try:
        if "parent" not in fields:
            report["warnings"].append("Sub-task parent information unavailable")
        elif fields["parent"] is None:
            reconcile_subject(api, item, None, cfg, report)
        else:
            task_id = fields["parent"]["id"]
            task = api.lookup(trackers["task"], ids["task"], task_id)
            if task is None:
                report["warnings"].append(f"Pending standard import of Jira Task {task_id}")
            else:
                reconcile_subject(api, item, task["id"], cfg, report)
                if reconcile_task_link:
                    reconcile_task(api, task, task_id, cfg, report)
    except AuditUnavailable:
        raise
    except Exception as exc:
        report["warnings"].append(f"Hierarchy: {exc}")
    try:
        reconcile_files(api, state, item["id"], fields["attachment"], report,
                        jira_key=key if not reconcile_task_link else None)
    except AuditUnavailable:
        raise
    except Exception as exc:
        report["warnings"].append(f"Attachments: {exc}")


def discover_scope(cfg, api, *, timing=NO_TIMING):
    scope = ImportScope.from_config(cfg)
    with timing.measure("project.jira_discovery"):
        issues = api.project_issues(cfg)
        subtasks, undetermined = scope.select(issues, project_key=cfg["project"], task_parent=api.task_parent)
    with timing.measure("project.codebeamer_inventory"):
        api.prepare_indexes(cfg)
    tasks = api.item_indexes[cfg["trackers"]["task"]]
    parent_ids = {str(parent["id"]) for issue in subtasks
                  if (parent := issue["fields"].get("parent")) and "id" in parent}
    linked_tasks = [issue for issue in issues
                    if str(issue["id"]) in tasks and not issue["fields"]["issuetype"]["subtask"]
                    and (not scope.restricted or str(issue["id"]) in parent_ids)]
    return subtasks, tasks, linked_tasks, undetermined


def sync_project(cfg, api, state, report, *, timing=NO_TIMING, audit=NO_AUDIT):
    subtasks, tasks, linked_tasks, undetermined = discover_scope(cfg, api, timing=timing)
    if not subtasks and "import_scope" not in cfg:
        raise ValueError("Jira search returned no sub-tasks for the configured TEST project")
    if undetermined:
        report["warnings"].append(f"Parent scope could not be determined for {undetermined} sub-task(s)")
    # Search results can omit fields. Fetch Jira tasks by ID before changing their links.
    report["discovered"] = {"subtasks": len(subtasks), "standard_imported_tasks": len(linked_tasks)}
    print(f"Checking {len(linked_tasks)} imported Task links and {len(subtasks)} sub-tasks",
          file=sys.stderr, flush=True)
    with timing.measure("project.task_links", task_count=len(linked_tasks)):
        for issue in linked_tasks:
            task_id = str(issue["id"])
            try:
                with audit.issue(issue["key"], task_id):
                    reconcile_task(api, tasks[task_id], task_id, cfg, report)
            except AuditUnavailable:
                raise
            except Exception as exc:
                report["warnings"].append(f"{issue['key']} hierarchy: {exc}")

    report["items"] = []
    for index, child in enumerate(subtasks, start=1):
        key = child["key"]
        with timing.measure("subtask.console_progress", jira_key=key):
            print(f"[{index}/{len(subtasks)}] {key}", file=sys.stderr, flush=True)
        with timing.measure("subtask.db_begin", jira_key=key) as begin:
            item_run_id = state.begin()
            begin["item_run_id"] = item_run_id
        item_report = {"run_id": item_run_id, "project_run_id": report["run_id"], "changes": [], "warnings": []}
        try:
            with timing.measure("subtask.sync", jira_key=key, item_run_id=item_run_id), audit.issue(key, str(child["id"])):
                sync(cfg, api, state, item_report, child=child, reconcile_task_link=False)
        except AuditUnavailable as exc:
            item_report["error"] = str(exc)
            state.finish(item_run_id, item_report)
            report["items"].append(item_report)
            raise
        except Exception as exc:
            item_report["error"] = str(exc)
        with timing.measure("subtask.db_finish", jira_key=key, item_run_id=item_run_id):
            state.finish(item_run_id, item_report)
        report["items"].append(item_report)
    report["summary"] = {
        "processed": len(report["items"]),
        "changed": sum(bool(item["changes"]) for item in report["items"]),
        "with_warnings": sum(bool(item["warnings"]) for item in report["items"]),
        "failed": sum("error" in item for item in report["items"]),
    }


def preview_scope(config_path):
    cfg = json.loads(Path(config_path).read_text(encoding="utf-8-sig"))
    api = Services(cfg)
    api.verify_fields(cfg)
    subtasks, tasks, linked_tasks, undetermined = discover_scope(cfg, api)
    pending = sum(not issue["fields"].get("parent")
                  or str(issue["fields"]["parent"].get("id")) not in tasks for issue in subtasks)
    return {"project": cfg["project"], "matching_subtasks": len(subtasks),
            "target_tracker_id": cfg["trackers"]["subtask"], "pending_parent_tasks": pending,
            "scope_undetermined": undetermined, "standard_imported_tasks_to_check": len(linked_tasks)}


def run(config_path, *, full=False, audited=False):
    from pilot_state import project_state
    cfg = json.loads(Path(config_path).read_text(encoding="utf-8-sig"))
    if "import_scope" in cfg:
        ImportScope.from_config(cfg)
        if not full:
            raise ValueError("Use a full project run to apply the saved import scope")
    trackers = cfg["trackers"]
    tracker_ids = [trackers[t] for t in ("epic", "task", "subtask")]
    if any(type(t) is not int or t <= 0 for t in tracker_ids) or len(set(tracker_ids)) != 3:
        raise ValueError("Configure three distinct trackers")
    targets = [cfg["key_field"], cfg["jira_id_fields"]["subtask"], cfg["subject_field"],
               cfg["summary_field"], *cfg.get("text_fields", {}).values()]
    if any(type(t) is not int or t <= 0 for t in targets) or len(set(targets)) != len(targets):
        raise ValueError("Each field mapping needs a distinct target")
    if any(type(i) is not int or i <= 0 for i in cfg["jira_id_fields"].values()):
        raise ValueError("Configure positive integer Jira ID field IDs")
    api = Services(cfg)
    if full:
        api.cb_request_interval = 1.1
    scope = api.jira_url + "|" + cfg["project"] + "|" + api.cb_url
    with project_state(scope, persistent_identity=audited) as state:
        started = monotonic()
        report = {"run_id": state.begin(), "changes": [], "warnings": []}
        timing_path = None
        if full:
            timing_path = Path(config_path).resolve().parent / "reports" / f"full-sync-{report['run_id']}.timings.jsonl"
        with TimingLog(timing_path) as timing:
            api.timing = timing
            audit = AuditJournal(state.db, report["run_id"]) if audited else NO_AUDIT
            api.audit = audit
            try:
                if full:
                    report.update(project=cfg["project"], mode="full")
                with audit.record("sync.full" if full else "sync.single") as outcome:
                    if audited:
                        state.verify_identity_schema()
                    with timing.measure("project.verify_fields"):
                        api.verify_fields(cfg)
                    if full:
                        sync_project(cfg, api, state, report, timing=timing, audit=audit)
                    else:
                        with audit.issue(cfg["issue"]):
                            sync(cfg, api, state, report)
                    summary = report.get("summary", {})
                    if report["warnings"] or summary.get("with_warnings") or summary.get("failed"):
                        outcome["outcome"] = "partial"
            except Exception as exc:
                report["error"] = str(exc)
        if full:
            report["elapsed_seconds"] = round(monotonic() - started, 3)
            if timing.stream is not None:
                report["timing_log"] = timing_path.name
            if timing.error is not None:
                report["timing_log_error"] = timing.error
        state.finish(report["run_id"], report)
        return report


def preflight(config_path):
    cfg = json.loads(Path(config_path).read_text(encoding="utf-8-sig"))
    api = Services(cfg)
    api.verify_fields(cfg)
    print("Codebeamer field definitions: OK")
    issue = api.issue(cfg["issue"], ["project", "issuetype", "parent", "attachment"])
    fields = issue["fields"]
    if fields["project"]["key"] != cfg["project"] or not fields["issuetype"]["subtask"]:
        raise ValueError("Selected issue is outside the configured sub-task scope")
    return {
        "issue": issue["key"],
        "parent": (fields.get("parent") or {}).get("key"),
        "attachments": [attachment["filename"] for attachment in fields["attachment"]],
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("config")
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument("--preflight", action="store_true", help="Check Codebeamer fields and Jira issue without writes")
    modes.add_argument("--full", action="store_true", help="Sync the saved TEST project scope")
    modes.add_argument("--preview-scope", action="store_true",
                       help="Preview matching sub-tasks and pending Task links without writes")
    parser.add_argument("--audit", action="store_true", help="Persist remote request audit events in the migrated PostgreSQL database")
    args = parser.parse_args()
    if (args.preflight or args.preview_scope) and args.audit:
        parser.error("--audit requires a synchronization run")
    use_windows_trust_store()
    if args.preflight:
        print(json.dumps(preflight(args.config), indent=2))
        raise SystemExit(0)
    if args.preview_scope:
        print(json.dumps(preview_scope(args.config), indent=2))
        raise SystemExit(0)
    report = run(args.config, full=args.full, audited=args.audit)
    if args.full:
        directory = Path(args.config).resolve().parent / "reports"
        directory.mkdir(exist_ok=True)
        path = directory / f"full-sync-{report['run_id']}.json"
        path.write_text(json.dumps(report, indent=2), encoding="utf-8")
        print(f"Run {report['run_id']} summary: {json.dumps(report.get('summary', {}))}")
        print(f"Elapsed: {report['elapsed_seconds']:.3f} s")
        if "timing_log" in report:
            print(f"Timing log: {directory / report['timing_log']}")
        if "timing_log_error" in report:
            print(report["timing_log_error"], file=sys.stderr)
        print(f"Task link updates: {len(report['changes'])}; project warnings: {len(report['warnings'])}")
        if "error" in report:
            print(report["error"], file=sys.stderr)
        print(f"Report: {path}")
        summary = report.get("summary", {})
        raise SystemExit(1 if "error" in report or summary.get("failed") else
                         2 if report["warnings"] or summary.get("with_warnings") else 0)
    print(json.dumps(report, indent=2))
    raise SystemExit(1 if "error" in report else 2 if report["warnings"] else 0)
