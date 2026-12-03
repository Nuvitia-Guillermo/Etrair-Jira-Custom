import os
from pathlib import Path
import unittest
from unittest.mock import Mock
from uuid import uuid4

from pilot import Services
from sync_audit import AuditJournal, AuditUnavailable


class AuditTests(unittest.TestCase):
    def setUp(self):
        self.db = Mock()
        self.api = Services.__new__(Services)
        self.api.cb_url = "https://cb.example.org/api/v3"
        self.api.cb_request_interval = 0
        self.api.cb = Mock()
        self.api.audit = AuditJournal(self.db, 17)

    def test_persists_attempt_before_request_and_correlates_outcome(self):
        response = Mock(status_code=200, content=b"{}", **{"json.return_value": {"id": 5}})

        def request(*args, **kwargs):
            events = self.events()
            self.assertEqual(len(events), 1)
            self.assertEqual(events[0][10:13], ("attempt", None, None))
            return response

        self.api.cb.request.side_effect = request
        with self.api.audit.issue("DEMO-3", "300"):
            self.api.call("POST", "/trackers/3/items", json={"name": "private value"})
        first, last = self.events()
        self.assertEqual(first[:10], last[:10])
        self.assertEqual(last[1:5], (17, "cli", "DEMO-3", "300"))
        self.assertEqual(last[9:13], (True, "outcome", "succeeded", 200))
        self.assertNotIn("private value", repr(self.events()))

    def test_interruption_leaves_unresolved_write(self):
        self.api.cb.request.side_effect = KeyboardInterrupt
        with self.assertRaises(KeyboardInterrupt):
            self.api.call("POST", "/trackers/3/items")
        self.assertEqual([row[10] for row in self.events()], ["attempt"])

    def test_remote_failure_records_sanitized_uncertainty(self):
        self.api.cb.request.side_effect = TimeoutError("private connection details")
        with self.assertRaises(TimeoutError):
            self.api.call("POST", "/trackers/3/items")
        self.assertEqual(self.events()[-1][10:], ("outcome", "uncertain", None, "TimeoutError"))

    def test_audit_failure_blocks_remote_requests(self):
        self.db.execute.side_effect = OSError("database unavailable")
        for _ in range(2):
            with self.assertRaises(AuditUnavailable):
                self.api.call("POST", "/trackers/3/items")
        self.api.cb.request.assert_not_called()
        self.db.execute.assert_called_once()

    def test_lost_outcome_blocks_later_requests(self):
        self.db.execute.side_effect = [None, OSError("database unavailable")]
        self.api.cb.request.return_value = Mock(status_code=200, content=b"")
        with self.assertRaises(AuditUnavailable):
            self.api.call("POST", "/trackers/3/items")
        with self.assertRaises(AuditUnavailable):
            self.api.call("GET", "/items/5")
        self.api.cb.request.assert_called_once()

    def events(self):
        return [entry.args[1] for entry in self.db.execute.call_args_list]


@unittest.skipUnless(os.environ.get("ETRAIR_AUDIT_TEST_DSN"), "Requires a disposable PostgreSQL database")
class AuditMigrationTest(unittest.TestCase):
    def test_additive_migration_and_unresolved_write_view(self):
        import psycopg
        from psycopg import sql
        from pilot_state import State

        root = Path(__file__).resolve().parent
        migrations = [path.read_text(encoding="utf-8") for path in sorted((root / "migrations").glob("*.sql"))]
        schema = sql.Identifier(f"audit_test_{uuid4().hex}")
        with psycopg.connect(os.environ["ETRAIR_AUDIT_TEST_DSN"], autocommit=True) as db:
            db.execute(sql.SQL("CREATE SCHEMA {}").format(schema))
            try:
                db.execute(sql.SQL("SET search_path TO {}").format(schema))
                db.execute((root / "schema.sql").read_text(encoding="utf-8"))
                run_id = db.execute("INSERT INTO pilot_run (scope, report) VALUES "
                                    "('test', '{\"prior\": true}') RETURNING id").fetchone()[0]
                db.execute("INSERT INTO pilot_attachment (scope, item, jira_file, cb_file) "
                           "VALUES ('test', 5, '7', 9)")
                for migration in migrations:
                    db.execute(migration)
                journal = AuditJournal(db, run_id)
                with journal.record("codebeamer.subtask_create", mutating=True) as outcome:
                    outcome["status"] = 201
                with self.assertRaises(KeyboardInterrupt):
                    with journal.record("codebeamer.attachment_upload", mutating=True):
                        raise KeyboardInterrupt
                for migration in migrations:
                    db.execute(migration)
                self.assertEqual(db.execute("SELECT report FROM pilot_run WHERE id=%s", (run_id,)).fetchone(),
                                 ({"prior": True},))
                self.assertEqual(db.execute("SELECT jira_file, cb_file FROM pilot_attachment").fetchall(),
                                 [("7", 9)])
                self.assertEqual(db.execute("SELECT action, outcome FROM sync_unresolved_write").fetchall(),
                                 [("codebeamer.attachment_upload", None)])

                state = State(db, "test", persistent_identity=True)
                state.verify_identity_schema()
                item_resource = "jira-issue:300/cb-tracker:3"
                attachment_resource = "jira-file:8/cb-item:5"
                with journal.record("codebeamer.subtask_create", mutating=True, resource=item_resource) as outcome:
                    outcome["status"] = 201
                with journal.record("codebeamer.attachment_upload", mutating=True, resource=attachment_resource) as outcome:
                    outcome["status"] = 201

                with self.assertRaisesRegex(ValueError, "Verify the earlier"):
                    state.guard_create("codebeamer.subtask_create", item_resource)
                with self.assertRaisesRegex(ValueError, "Verify the earlier"):
                    state.guard_create("codebeamer.attachment_upload", attachment_resource)
                State(db, "other", persistent_identity=True).guard_create("codebeamer.subtask_create", item_resource)
                recovery = state.begin()
                state.confirm_item(300, 3, 5, recovery)
                state.confirm_item(300, 3, 5, recovery)
                state.remember(5, "8", 10, run_id=recovery)

                self.assertEqual(state.verified_item(300, 3), 5)
                self.assertEqual(state.files(5), {"7": 9, "8": 10})
                self.assertEqual(db.execute("SELECT verified_target_id FROM sync_write_resolution "
                                            "ORDER BY verified_target_id").fetchall(), [(5,), (10,)])
                state.guard_create("codebeamer.subtask_create", item_resource)
                state.guard_create("codebeamer.attachment_upload", attachment_resource)
                with self.assertRaisesRegex(ValueError, "Conflicting Codebeamer item"):
                    state.confirm_item(300, 3, 6, recovery)
            finally:
                db.execute("ROLLBACK")
                db.execute(sql.SQL("DROP SCHEMA {} CASCADE").format(schema))
