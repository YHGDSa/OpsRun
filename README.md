<p align="right"><a href="README.zh-CN.md">简体中文</a> · <b>English</b></p>

# OpsRun

An evidence-driven operations console for fault diagnosis and human-in-the-loop container repair. Built with **FastAPI**, **SSE**, **LangGraph (`StateGraph` + `SqliteSaver`)**, and **SQLite**, OpsRun combines deterministic rule fast paths with bounded LLM escalation, crash-resilient approval interrupts, and independent recovery probes.

![OpsRun diagnosis, approval, and independent verification](docs/assets/flow.svg)

## Key Capabilities

| Module | Design & Behavior |
| --- | --- |
| **Durable Workflow** | Native LangGraph `StateGraph` + `SqliteSaver` with `interrupt()` / `Command(resume)` — pending approvals survive full OS process restarts without losing ticket history |
| **Hybrid Diagnosis** | Zero-LLM rule fast path handles clear faults and healthy checks; ambiguous anomalies escalate to DeepSeek with structured evidence references and cross-ticket token budgets |
| **Controlled Execution** | Human approval binds tightly to the request digest and re-verifies container ID / image fingerprint; SQLite records an intent ledger before single-shot dispatch and blocks replay on unknown write outcomes |
| **Operations Console** | FastAPI + SSE real-time stream displaying workflow nodes, collected evidence, approval cards, action receipts, and ticket history, plus cooldown-deduplicated background watching |

### Validation Summary

- **Automated Test Suite**: **160 tests / 291 subtests** passing across workflow persistence, approval binding, replay protection, and console APIs ([validation log](docs/releases/opsrun-phase3-v0.3.0-20261207.validation.json)).
- **Live Docker Verification (Ubuntu)**: Deployed against 4 read-only containers and 1 repairable container — verified cross-process restart recovery of pending approvals, single-shot container restart followed by **3 consecutive HTTP 200 recovery probes**, duplicate approval rejection (`HTTP 409`), and rule-first cost control (real LLM invoked on only **3/36** tasks / **3,400 tokens**; [release summary](docs/PHASE3_PUBLIC_RELEASE.md)).

## Try the Local Demo

Requires Python 3.11 or 3.12 (runs completely offline with a persistent local simulator and deterministic model stub):

```bash
git clone https://github.com/YHGDSa/OpsRun.git
cd OpsRun
python -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements-app.txt
python -m opsrun_app.api --demo
```

On Windows PowerShell, use `.\.venv\Scripts\python.exe` for the last two commands. Open **http://127.0.0.1:8080**, trigger a simulated container outage (**模拟停止**), run diagnosis, and inspect the approval card — approving executes a single repair dispatch and records three independent recovery probes. Restarting the server against the same data directory resumes pending approvals cleanly.

![Local Demo recovery receipt and verification](docs/phase3-local-evidence/demo-recovered.png)

## Run Tests

```bash
python -m pip install pytest-subtests
python -c "from pathlib import Path; Path('.runs').mkdir(exist_ok=True)"
python -B -m pytest tests tests_app -q
```

Earlier baseline evaluation comparing LLM vs. rule diagnosis (`12/14` vs. `14/14`) is archived in [eval/reports/release-v1/FORMAL_RESULTS.md](eval/reports/release-v1/FORMAL_RESULTS.md).

## Real Container Deployment & Scope

To connect real Docker targets, copy [config/targets.example.yaml](config/targets.example.yaml) to a local config file and register target containers, permissions, probes, and runbooks (see [opsrun_app/README.md](opsrun_app/README.md)).

- **Security & access boundary**: Binds to `127.0.0.1` by default without built-in login/RBAC; intended for local use or SSH port forwarding.
- **Failure semantics**: Unknown external write outcomes intentionally block automatic replay and require operator reconciliation. Production runbook sandboxing and `systemd` packaging are roadmap items.
- Additional architecture notes: [Detailed technical guide (ZH)](README-DETAILS.zh-CN.md) · [Release scope](docs/PHASE3_PUBLIC_RELEASE.md)
