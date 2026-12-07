# OpsRun Phase 3 — v0.3.0

Packaged 2026-12-07 (Asia/Hong_Kong). Local source release; no Git tag,
GitHub publication, remote deployment change or paid model request was performed.

## Start the local Demo

From the extracted release root, with Python 3.11 or 3.12:

```sh
python -m venv .venv
# Activate .venv with the command appropriate for your shell.
python -m pip install -r requirements-app.txt
python -m opsrun_app.api --demo
```

Open http://127.0.0.1:8080. Demo uses a persistent local simulator, not Docker
or a paid model. See opsrun_app/README.md for the full workflow and configuration.
requirements-release.lock.txt records the exact local validation environment;
requirements.lock remains the unchanged v1 dependency snapshot.

## Included capabilities

Native LangGraph StateGraph / SqliteSaver / interrupt / Command(resume),
Docker read tools, controlled start/restart with approval and a SQLite single
dispatch ledger, rule-first diagnosis, bounded configurable DeepSeek requests
with a durable batch budget, FastAPI + SSE + Web console, history and watcher.

## Validation and evidence

Before packaging, the current repository passed 160 tests (103 v1 + 57 app),
291 subtests, with 2 dependency deprecation warnings, in 34.31 seconds.
The release builder verified all 445 files in the frozen v1 delivery manifest.
The extracted package is separately tested before delivery; see the adjacent
release validation JSON. To rerun from the extracted root:

```sh
python -m pytest tests tests_app -q
python -m pip check
```

On Windows, set TEMP/TMP to a writable directory if the sandbox temp location
does not support atomic replacement. Run asyncio/API tests in a regular local
terminal; the Codex restricted sandbox can block local socketpair creation.

The M3 report records AC-1 through AC-10 accepted on 2026-12-05, an Ubuntu
deployment at loopback port 18088, and 3/36 returned deepseek-flash requests
(3,400 tokens). These are historical acceptance snapshots, not a fresh remote
health check or a new authorization to spend the remaining budget.

## Scope and exclusions

No secrets, actual targets.yaml, runtime databases, .venv, .git, full .runs
history, old release archives or remote-only start.sh/stop.sh are bundled.
Four explicitly allowlisted v1 replay inputs (three JSON files and one Python
entry point imported by an offline test) under .runs are included
solely to make the legacy regression tests self-contained. Legacy config and
integration scripts preserve historical values; they grant no current remote
or model authorization. Production config and credentials must be supplied
separately. This is a local handoff archive, not a sanitized public repository.

Production Runbook isolation, Web usage header and systemd --user remain
follow-up items. The original v1 diagnosis.md is included for regression tests.
Do not treat it as production guidance. Operational correctness and sustained
model reliability are not established by a handful of acceptance examples.

MANIFEST.json contains each payload file's size and SHA-256; the adjacent
.zip.sha256 verifies the complete archive. The manifest excludes itself.
