"""Persist audit attempts and outcomes independently of remote requests."""
from contextlib import contextmanager
from uuid import uuid4


class AuditUnavailable(RuntimeError):
    """Audit persistence failed and the run must stop issuing remote requests."""


class AuditJournal:
    def __init__(self, db=None, run_id=None, *, trigger_kind="cli"):
        self.db = db
        self.run_id = run_id
        self.trigger_kind = trigger_kind
        self.jira_key = None
        self.jira_issue_id = None
        self.failed = False

    @contextmanager
    def issue(self, key, issue_id=None):
        if self.db is None:
            yield
            return
        previous = self.jira_key, self.jira_issue_id
        self.jira_key, self.jira_issue_id = key, issue_id
        try:
            yield
        finally:
            self.jira_key, self.jira_issue_id = previous

    def _append(self, event, kind, outcome=None, http_status=None, error_type=None):
        if self.failed:
            raise AuditUnavailable("Audit unavailable. The sync has stopped issuing requests.")
        try:
            self.db.execute(
                "INSERT INTO sync_audit_event "
                "(operation_id, run_id, trigger_kind, jira_key, jira_issue_id, action, "
                "service, method, resource, mutating, event_kind, outcome, http_status, error_type) "
                "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)",
                (*event, kind, outcome, http_status, error_type),
            )
        except Exception as exc:
            self.failed = True
            raise AuditUnavailable("Could not save an audit event. Check PostgreSQL and the audit migration.") from exc

    @contextmanager
    def record(self, action, *, service=None, method=None, resource=None, mutating=False):
        result = {}
        if self.db is None:
            yield result
            return
        event = (uuid4(), self.run_id, self.trigger_kind, self.jira_key, self.jira_issue_id,
                 action, service, method, resource, mutating)
        self._append(event, "attempt")
        try:
            yield result
        except Exception as exc:
            if not self.failed:
                status = result.get("status")
                rejection = status is not None and 400 <= status < 500 and status != 408
                outcome = "uncertain" if mutating and not rejection else "failed"
                self._append(event, "outcome", outcome, status, type(exc).__name__)
            raise
        else:
            status = result.get("status")
            outcome = result.get("outcome", "succeeded")
            if status is not None and not 200 <= status < 300:
                outcome = "uncertain" if mutating and (status < 400 or status == 408 or status >= 500) else "failed"
            self._append(event, "outcome", outcome, status)


NO_AUDIT = AuditJournal()
