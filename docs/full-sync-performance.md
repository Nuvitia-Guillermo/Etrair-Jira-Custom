# Full-sync performance follow-up

## TEST baseline

The first completed TWV2 full sync was run 5 on 2 December 2026. PostgreSQL recorded a start at 17:24:47.145333 UTC and a finish at 17:43:48.648671 UTC, for an elapsed time of 19 minutes and 1.503 seconds.

The run report records 159 imported Tasks checked and 157 Task parent links updated. It records 39 subtasks processed, 38 created and linked, and one with no recorded changes. No warnings, failures, or attachment transfers were reported. Use a repeat run with unchanged Jira data to measure the cost of checking items that need no updates.

The pilot records the start and finish of each run in PostgreSQL. From a session connected to the TEST pilot database, use the ID from the report filename:

```sql
SELECT id, started, finished, finished - started AS elapsed
FROM pilot_run
WHERE id = 5;
```

Individual subtasks have their own run records. To find the slowest items within the same full sync:

```sql
SELECT report->>'jira_key' AS jira_key, finished - started AS elapsed
FROM pilot_run
WHERE report->>'project_run_id' = '5'
  AND finished IS NOT NULL
ORDER BY elapsed DESC
LIMIT 10;
```

The console displayed `TWV2-6` during the apparent pause. Its database record (run 9) shows it finished in 3.302 seconds at 17:28:04.843 UTC, after creation and linking without warnings. The 20 slowest completed subtasks in the timing export each took at most 3.341 seconds. The export shows other subtasks running around 17:42 UTC. Use all item records to locate the gap in the recorded timeline:

```sql
WITH timeline AS (
    SELECT report->>'jira_key' AS jira_key, started,
           LAG(report->>'jira_key') OVER (ORDER BY started, id) AS previous_item,
           LAG(finished) OVER (ORDER BY started, id) AS previous_finished
    FROM pilot_run
    WHERE report->>'project_run_id' = '5'
)
SELECT previous_item, jira_key AS next_item, previous_finished, started AS next_started,
       started - previous_finished AS gap
FROM timeline
WHERE previous_finished IS NOT NULL
ORDER BY gap DESC
LIMIT 5;
```

The query found a gap of 13 minutes and 50.385 seconds between the recorded finish of `TWV2-6` and the recorded start of `TWV2-8`. The next-largest gap was 1.885 milliseconds. The long gap accounts for about 73% of run 5. There are no Jira or Codebeamer calls at this boundary. The runner finishes the previous PostgreSQL record, prints and flushes the next progress line to standard error, and opens the next PostgreSQL record. The existing timestamps do not identify which step was delayed.

## Unchanged-data baseline

TWV2 full sync run 45 finished in 80.482 seconds on 3 December 2026. It checked 159 standard-imported Tasks and processed 39 subtasks with zero changes, warnings, or failures. All 846 timing events were paired. The gap between the `TWV2-6` database finish and `TWV2-8` database begin was under 1 ms based on the log event timestamps. Run 45 did not reproduce the run 5 pause.

| Measured activity | Time | Observations |
| --- | ---: | --- |
| Codebeamer pacing waits | 52.104 s | 48 waits, about 65% of the total |
| Codebeamer requests | 0.665 s | 51 GETs, all HTTP 200 |
| Jira Task reads | 25.669 s | 159 GETs, all HTTP 200 |
| Jira discovery requests | 1.893 s | Five search requests, all HTTP 200 |

These are timings of individual operations. The enclosing project and subtask timings include their API calls and waits, so they should not be added to this table. The highest-impact performance work is to reduce repeated requests during unchanged runs. Check whether the Codebeamer inventory provides sufficient data to validate known items safely, and use changed Jira items plus pending links to limit routine parent checks. Keep periodic full reconciliation.

## Next working session

1. Use run 45 as the no-change baseline and reduce avoidable requests. Design incremental sync with a durable checkpoint and periodic full reconciliation. Account for parent changes, pending links from the standard integration, and attachment changes.
2. Test two project workers under the central scheduler with one active run per project and a shared Codebeamer request budget per instance. Confirm that concurrently enabled projects have disjoint write targets. Compare elapsed time, throughput, and 429s with serial runs before considering concurrency within a project.

The pilot currently processes subtasks sequentially and spaces Codebeamer request starts at least 1.1 seconds apart per full-sync process. Independently launched processes do not share that limit.

## Audit and issue management requirements

Every integration operation must produce a structured event. The audit trail must cover scheduled and manual runs, configuration and mapping changes, item and attachment operations, link and status changes, skipped operations, retries, failures, and interrupted runs. Operations that change external data must record the attempt and its outcome so a restart can distinguish completed work from work that needs reconciliation.

Each event must include a UTC timestamp, the project and run ID, the action, the triggering user or scheduler when known, the service identity used, the relevant Jira or Codebeamer IDs, and the outcome. Changes must identify the fields or relationships affected and their previous and new values where those values can be recorded safely. Failed actions must include an error code or sanitized message, the retry attempt, and enough context to investigate.

The audit history must persist across restarts and support filtering and export by date, project, run, item, action, actor, and outcome. Define access and retention before production deployment. Keep credentials, authorization headers, and attachment contents out of logs.

The current full-sync timing file provides local diagnostics. The durable audit history and export are pending.
