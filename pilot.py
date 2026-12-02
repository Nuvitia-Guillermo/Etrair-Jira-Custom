"""Synchronize one configured TEST sub-task with its standard-imported parents."""
import argparse
from base64 import b64encode
import json
import os
from pathlib import Path
from time import sleep
from urllib.parse import quote, urlsplit

MAX_ATTACHMENT_BYTES = 25 * 1024 * 1024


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
    def __init__(self, cfg):
        import requests

        self.jira_url = endpoint(cfg["jira_url"])
        self.cb_url = endpoint(cfg["cb_url"]) + "/api/v3"
        self.jira = requests.Session()
        self.cb = requests.Session()
        self.jira.auth = (os.environ["ETRAIR_JIRA_USER"], os.environ["ETRAIR_JIRA_TOKEN"])
        self.cb.auth = utf8_basic_auth(os.environ["ETRAIR_CB_USER"], os.environ["ETRAIR_CB_PASSWORD"])

    def issue(self, key, fields):
        response = self.jira.get(self.jira_url + "/rest/api/3/issue/" + quote(str(key), safe=""),
                                 params={"fields": ",".join(fields)}, timeout=(10, 60),
                                 allow_redirects=False)
        self.require_success(response)
        return response.json()

    @staticmethod
    def require_success(response):
        response.raise_for_status()
        if not 200 <= response.status_code < 300:
            raise ValueError(f"Unexpected HTTP response {response.status_code}")

    def call(self, method, path, **kwargs):
        for attempt in range(3):
            response = self.cb.request(method, self.cb_url + path, timeout=(10, 120),
                                       allow_redirects=False, **kwargs)
            if response.status_code != 429 or method != "GET" or attempt == 2:
                break
            retry_after = response.headers.get("Retry-After")
            delay = int(retry_after) if retry_after and retry_after.isascii() and retry_after.isdecimal() else 2 ** (attempt + 1)
            if delay > 30:
                break
            sleep(max(1, delay))
        self.require_success(response)
        return response.json() if response.content else None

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
        matches = []
        query = f"tracker.id IN ({int(tracker)}) ORDER BY item.id ASC"
        for item in self.pages("/items/query", "items", queryString=query):
            if self.matches_identity(item, tracker, field_id, jira_id):
                matches.append(item)
        if len(matches) > 1:
            raise ValueError(f"Multiple Codebeamer items match Jira ID {jira_id}")
        return matches[0] if matches else None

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
        with self.jira.get(self.jira_url + "/rest/api/3/attachment/content/" + source,
                           params={"redirect": "false"}, stream=True, timeout=(10, 120),
                           allow_redirects=False) as response:
            self.require_success(response)
            content = bytearray()
            for chunk in response.iter_content(chunk_size=65536):
                if len(content) + len(chunk) > size:
                    raise ValueError("Attachment response exceeds declared Jira size")
                content.extend(chunk)
        if len(content) != size:
            raise ValueError("Attachment byte count does not match Jira metadata")
        files = {"attachments": (filename, bytes(content), attachment.get("mimeType") or "application/octet-stream")}
        result = self.call("POST", f"/items/{item}/attachments", files=files)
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
    api.call("PUT", f"/items/{item['id']}/fields", json={"fieldValues": [{
        "fieldId": cfg["subject_field"], "type": "ChoiceFieldValue",
        "values": [{"id": x, "type": "TrackerItemReference"} for x in desired]}]})
    report["changes"].append(f"Updated parent link on {item['id']}")


def reconcile_files(api, state, item, attachments, report):
    if not isinstance(attachments, list):
        raise ValueError("Attachment inventory unavailable")
    sources = {str(int(a["id"])): a for a in attachments}
    if len(sources) != len(attachments):
        raise ValueError("Duplicate Jira attachment IDs in source inventory")
    owned = state.files(item)
    path = f"/items/{item}/attachments"
    existing = {v["id"]: v for v in api.pages(path, "attachments")}
    names = {v["name"] for v in existing.values()}
    for key, attachment in sources.items():
        try:
            if owned.get(key) in existing:
                continue
            if attachment["filename"] in names:
                raise ValueError("A file with this name exists without a matching ownership record")
            target = api.upload(item, attachment)
            state.remember(item, key, target)
            names.add(attachment["filename"])
            report["changes"].append(f"Imported Jira attachment {key}")
        except Exception as exc:
            report["warnings"].append(f"Attachment {key}: {exc}")
    for key in owned.keys() - sources.keys():
        try:
            target = owned[key]
            if target in existing:
                api.call("DELETE", f"{path}/{target}")
            state.removed(item, key)
            report["changes"].append(f"Removed imported attachment {key}")
        except Exception as exc:
            report["warnings"].append(f"Attachment {key} removal: {exc}")


def sync(cfg, api, state, report):
    trackers = cfg["trackers"]
    ids = cfg["jira_id_fields"]
    text_fields = cfg.get("text_fields", {})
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

    known_id = state.known_item(key)
    if known_id is None:
        item = api.lookup(trackers["subtask"], ids["subtask"], issue_id)
    else:
        item = api.call("GET", f"/items/{known_id}")
        if not api.matches_identity(item, trackers["subtask"], ids["subtask"], issue_id):
            raise ValueError(f"Previously synchronized item {known_id} no longer matches Jira ID {issue_id}")
    if item is None:
        item = api.call("POST", f"/trackers/{trackers['subtask']}/items",
                        json={"name": fields["summary"], "customFields": desired})
        report["changes"].append(f"Created sub-task {item['id']}")
    else:
        stored = {f["fieldId"]: f.get("value") for f in item.get("customFields", [])}
        changed = [f for f in desired if stored.get(f["fieldId"]) != f["value"]]
        if item["name"] != fields["summary"]:
            changed.append(field(cfg["summary_field"], "TextFieldValue", fields["summary"]))
        if changed:
            api.call("PUT", f"/items/{item['id']}/fields", json={"fieldValues": changed})
            report["changes"].append(f"Updated fields on {item['id']}")
    report["cb_item"] = item["id"]
    try:
        # Fetch the current item because the create response may only contain an ID.
        current = api.call("GET", f"/items/{item['id']}")
        if "parent" not in fields:
            report["warnings"].append("Sub-task parent information unavailable")
        elif fields["parent"] is None:
            reconcile_subject(api, current, None, cfg, report)
        else:
            task_id = fields["parent"]["id"]
            task = api.lookup(trackers["task"], ids["task"], task_id)
            if task is None:
                report["warnings"].append(f"Pending standard import of Jira Task {task_id}")
            else:
                reconcile_subject(api, current, task["id"], cfg, report)
                jira_task = api.issue(task_id, ["parent", "project"])["fields"]
                if jira_task["project"]["key"] != cfg["project"] or "parent" not in jira_task:
                    report["warnings"].append("Task parent information unavailable for this project")
                elif jira_task["parent"] is None:
                    reconcile_subject(api, task, None, cfg, report)
                else:
                    epic_id = jira_task["parent"]["id"]
                    epic = api.lookup(trackers["epic"], ids["epic"], epic_id)
                    if epic:
                        reconcile_subject(api, task, epic["id"], cfg, report)
                    else:
                        report["warnings"].append(f"Pending standard import of Jira Epic {epic_id}")
    except Exception as exc:
        report["warnings"].append(f"Hierarchy: {exc}")
    try:
        reconcile_files(api, state, item["id"], fields["attachment"], report)
    except Exception as exc:
        report["warnings"].append(f"Attachments: {exc}")


def run(config_path):
    from pilot_state import project_state
    cfg = json.loads(Path(config_path).read_text(encoding="utf-8-sig"))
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
    scope = api.jira_url + "|" + cfg["project"] + "|" + api.cb_url
    with project_state(scope) as state:
        report = {"run_id": state.begin(), "changes": [], "warnings": []}
        try:
            api.verify_fields(cfg)
            sync(cfg, api, state, report)
        except Exception as exc:
            report["error"] = str(exc)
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
    parser.add_argument("--preflight", action="store_true", help="Check Codebeamer fields and Jira issue without writes")
    args = parser.parse_args()
    use_windows_trust_store()
    if args.preflight:
        print(json.dumps(preflight(args.config), indent=2))
        raise SystemExit(0)
    report = run(args.config)
    print(json.dumps(report, indent=2))
    raise SystemExit(1 if "error" in report else 2 if report["warnings"] else 0)
