"""Durable, project-scoped pilot run and file records."""
from contextlib import contextmanager
import json
import os

import psycopg


@contextmanager
def project_state(scope, *, persistent_identity=False):
    with psycopg.connect(os.environ["ETRAIR_PG_DSN"], autocommit=True) as db:
        locked = db.execute("SELECT pg_try_advisory_lock(hashtextextended(%s,0))", (scope,)).fetchone()[0]
        if not locked:
            raise RuntimeError("Project sync already running")
        yield State(db, scope, persistent_identity=persistent_identity)


class State:
    def __init__(self, db, scope, *, persistent_identity=False):
        self.db = db
        self.scope = scope
        self.persistent_identity = persistent_identity

    def verify_identity_schema(self):
        self.db.execute("SELECT 1 FROM sync_item_identity LIMIT 0")
        self.db.execute("SELECT 1 FROM sync_write_resolution LIMIT 0")

    def begin(self):
        return self.db.execute(
            "INSERT INTO pilot_run(scope) VALUES (%s) RETURNING id", (self.scope,)
        ).fetchone()[0]

    def finish(self, run_id, report):
        self.db.execute("UPDATE pilot_run SET finished=now(), report=%s::jsonb WHERE id=%s",
                        (json.dumps(report), run_id))

    def known_item(self, jira_key):
        row = self.db.execute(
            "SELECT report->>'cb_item' FROM pilot_run WHERE scope=%s AND report->>'jira_key'=%s "
            "AND report->>'cb_item' IS NOT NULL ORDER BY id DESC LIMIT 1",
            (self.scope, jira_key),
        ).fetchone()
        return int(row[0]) if row else None

    def verified_item(self, jira_issue_id, tracker):
        stored = self.db.execute(
            "SELECT cb_tracker, cb_item FROM sync_item_identity WHERE scope=%s AND jira_issue_id=%s",
            (self.scope, str(jira_issue_id)),
        ).fetchone()
        if stored is None:
            return None
        if stored[0] != tracker:
            raise ValueError(f"Jira item {jira_issue_id} is registered in Codebeamer tracker {stored[0]}")
        return stored[1]

    def confirm_item(self, jira_issue_id, tracker, item, run_id):
        with self.db.transaction():
            saved = self.db.execute(
                "INSERT INTO sync_item_identity (scope, jira_issue_id, cb_tracker, cb_item) "
                "VALUES (%s, %s, %s, %s) ON CONFLICT (scope, jira_issue_id) DO NOTHING RETURNING cb_item",
                (self.scope, str(jira_issue_id), tracker, item),
            ).fetchone()
            if saved is None and self.verified_item(jira_issue_id, tracker) != item:
                raise ValueError(f"Conflicting Codebeamer item for Jira ID {jira_issue_id}")
            self.confirm_write("codebeamer.subtask_create", f"jira-issue:{jira_issue_id}/cb-tracker:{tracker}",
                               run_id, item)

    def guard_create(self, action, resource):
        previous = self.db.execute(
            "SELECT pending.operation_id FROM sync_unresolved_write AS pending "
            "JOIN pilot_run ON pilot_run.id=pending.run_id "
            "WHERE pilot_run.scope=%s AND pending.action=%s AND pending.resource=%s "
            "ORDER BY pending.attempted_at LIMIT 1", (self.scope, action, resource),
        ).fetchone()
        if previous is not None:
            raise ValueError(f"Verify the earlier {action} operation {previous[0]} before retrying")

    def confirm_write(self, action, resource, run_id, target_id):
        self.db.execute(
            "INSERT INTO sync_write_resolution (attempt_event_id, verified_by_run, verified_target_id) "
            "SELECT event.event_id, %s, %s FROM sync_audit_event AS event "
            "JOIN sync_unresolved_write AS pending ON pending.operation_id=event.operation_id "
            "JOIN pilot_run ON pilot_run.id=event.run_id "
            "WHERE pilot_run.scope=%s AND event.event_kind='attempt' "
            "AND event.action=%s AND event.resource=%s ON CONFLICT DO NOTHING",
            (run_id, target_id, self.scope, action, resource),
        )

    def files(self, item):
        return dict(self.db.execute("SELECT jira_file, cb_file FROM pilot_attachment "
                                    "WHERE scope=%s AND item=%s AND removed IS NULL",
                                    (self.scope, item)).fetchall())

    def remember(self, item, source, target, *, run_id=None):
        with self.db.transaction():
            self.db.execute("INSERT INTO pilot_attachment(scope,item,jira_file,cb_file) VALUES (%s,%s,%s,%s) "
                            "ON CONFLICT(scope,item,jira_file) DO UPDATE SET cb_file=excluded.cb_file, removed=NULL",
                            (self.scope, item, source, target))
            if self.persistent_identity:
                self.confirm_write("codebeamer.attachment_upload", f"jira-file:{source}/cb-item:{item}",
                                   run_id, target)

    def removed(self, item, source):
        self.db.execute("UPDATE pilot_attachment SET removed=now() WHERE scope=%s AND item=%s AND jira_file=%s",
                        (self.scope, item, source))
