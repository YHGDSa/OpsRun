<p align="right"><a href="README.zh-CN.md">简体中文</a> · <b>English</b></p>

# OpsRun

A local operations console for evidence-based diagnosis and human-approved container repair. Phase 3 adds a FastAPI web interface, SSE events, native LangGraph approval interrupts, and durable SQLite workflow and dispatch records.

![OpsRun diagnosis, approval, and independent verification](docs/assets/flow.svg)

## Try the local Demo

Use Python 3.11 or 3.12.

```bash
git clone https://github.com/YHGDSa/OpsRun.git
cd OpsRun
python -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements-app.txt
python -m opsrun_app.api --demo
```

On Windows use `.\.venv\Scripts\python.exe` for the last two commands. Open **http://127.0.0.1:8080**.

Choose **模拟停止** to simulate a stopped container, start diagnosis, inspect the approval card, then Approve or Reject. Approve dispatches one action and records three recovery samples. Pending approval survives a service restart with the same data directory. Demo uses a persistent local simulator and a deterministic model substitute.

![Local Demo recovery receipt and verification](docs/phase3-local-evidence/demo-recovered.png)

## Phase 3 · v0.3.0

| Component | Implemented behavior |
| --- | --- |
| Workflow | Native StateGraph, SqliteSaver, interrupt, and Command(resume) |
| Diagnosis | Rule-first routing with bounded optional DeepSeek analysis and evidence references |
| Repair | Registered container start/restart, request-bound human approval, SQLite intent before one dispatch |
| Console | FastAPI, SSE, evidence view, approval card, receipts, ticket history |
| Watcher and budgets | Persistent inspection controls, cooldown deduplication, durable cross-ticket model request limits |

The supplied release validation records **160 passing tests and 291 passing subtests**, with two dependency deprecation warnings, using an existing Python 3.11 environment. [Release validation](docs/releases/opsrun-phase3-v0.3.0-20261207.validation.json)

The December 5 M3 report records AC-1 through AC-10 accepted, including approval recovery across service restart, one real container start, three HTTP 200 checks, and two read-only model tasks using **3 requests / 3,400 tokens**. These are historical acceptance results. [Public phase-three summary](docs/PHASE3_PUBLIC_RELEASE.md)

## Run the tests

```bash
python -m pip install pytest-subtests
python -c "from pathlib import Path; Path('.runs').mkdir(exist_ok=True)"
python -B -m pytest tests tests_app -q
```

The repository includes four allowlisted offline v1 replay fixtures under `.runs/`. The original v1 results remain **model 12/14, fixed rules 14/14** in their frozen evaluation. [v1 results](eval/reports/release-v1/FORMAL_RESULTS.md)

## Real environments and limits

Copy [targets.example.yaml](config/targets.example.yaml) into a separate local configuration and register the intended containers, permissions, probes, and runbooks. Real model access requires operator-supplied credentials and a budget. See [application usage](opsrun_app/README.md).

The console binds to loopback by default and has no login/RBAC. It is intended for local access or an operator's SSH forwarding. Unknown external write outcomes require manual reconciliation. Production runbook isolation, a web usage header, and systemd user-service packaging remain follow-up items.

[Detailed v1 handover](README-DETAILS.zh-CN.md) · [Public release scope](docs/PHASE3_PUBLIC_RELEASE.md)
