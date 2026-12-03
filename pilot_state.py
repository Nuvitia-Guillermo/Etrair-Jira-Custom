"""Durable, project-scoped pilot run and file records."""
from contextlib import contextmanager
import json
import os

import psycopg


@contextmanager
def project_state(scope):
    with psycopg.connect(os.environ["ETRAIR_PG_DSN"], autocommit=True) as db:
        locked = db.execute("SELECT pg_try_advisory_lock(hashtextextended(%s,0))", (scope,)).fetchone()[0]
        if not locked:
            raise RuntimeError("Project sync already running")
        yield State(db, scope)


class State:
    def __init__(self, db, scope):
        self.db = db
        self.scope = scope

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

    def files(self, item):
        return dict(self.db.execute("SELECT jira_file, cb_file FROM pilot_attachment "
                                    "WHERE scope=%s AND item=%s AND removed IS NULL",
                                    (self.scope, item)).fetchall())

    def remember(self, item, source, target):
        self.db.execute("INSERT INTO pilot_attachment(scope,item,jira_file,cb_file) VALUES (%s,%s,%s,%s) "
                        "ON CONFLICT(scope,item,jira_file) DO UPDATE SET cb_file=excluded.cb_file, removed=NULL",
                        (self.scope, item, source, target))

    def removed(self, item, source):
        self.db.execute("UPDATE pilot_attachment SET removed=now() WHERE scope=%s AND item=%s AND jira_file=%s",
                        (self.scope, item, source))
