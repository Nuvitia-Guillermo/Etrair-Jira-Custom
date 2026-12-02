CREATE TABLE IF NOT EXISTS pilot_run (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    scope text NOT NULL,
    started timestamptz NOT NULL DEFAULT now(),
    finished timestamptz,
    report jsonb
);
CREATE TABLE IF NOT EXISTS pilot_attachment (
    scope text NOT NULL,
    item bigint NOT NULL,
    jira_file text NOT NULL,
    cb_file bigint NOT NULL,
    removed timestamptz,
    PRIMARY KEY (scope, item, jira_file)
);
