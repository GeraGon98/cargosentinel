# CargoSentinel

**Operational intelligence for logistics: it detects which shipments are at risk from
external events (hurricanes, earthquakes, port closures) and proposes actions that a person
approves.**

Open source project built as part of Código Facilito's AI Engineering bootcamp.

---

## The problem

In logistics operations, disruptions rarely start inside the company: a hurricane
approaches a port, an earthquake hits a route, customs holds a container. The information
exists, but it is scattered:

- **External signals** (weather, earthquakes, port notices) arrive through different
  channels, and nobody automatically cross-checks them against the operation.
- **Internal data** (shipments, routes, carriers, customers) lives in databases that
  require SQL knowledge or a report request.
- **Operational knowledge** (policies, SLAs, contracts, runbooks) sits in documents that
  have to be searched and read by hand in the middle of an emergency.

As a result, the operations analyst reacts late: they learn about the impact after the
customer has already called, and they make decisions without the applicable policy or
penalty at hand.

## The proposal

CargoSentinel acts as a **copilot for the operations analyst**. It brings those three
sources together in one place and answers three questions:

1. **What is happening outside?** It ingests external disruption events.
2. **What part of my operation does it affect?** It links each event to the exposed
   shipments.
3. **What should I do?** It assesses the risk, looks up the applicable policies, and
   suggests actions (delay report, reroute, customer notification).

The analyst works through a **natural-language chat**: they can ask "which shipments are
headed to Houston and at risk?" or "what penalty applies to the carrier of SHP-0001?"
without writing SQL or digging through document folders.

## Why this project?

- **It is a real, measurable use case.** Logistics combines structured data, documents, and
  external events, which forces the system to solve the same problems any production AI
  system faces, not just those of a generic chatbot.
- **It exercises the whole bootcamp curriculum in a single system:** structured output,
  tool calling, MCP, RAG, knowledge graphs, memory, security, and evaluation. Each course
  module becomes a product capability.
- **Decisions have consequences.** Rerouting a shipment costs money. That justifies
  designing carefully what the AI can do on its own and what it cannot.

## Design principles

These are the decisions that drive the architecture, and the reasoning behind each one.

### 1. The AI proposes, the human decides

The system **never executes, on its own, an action that changes the operation**. Tools are
classified into three risk levels:

| Level | What it does | Example |
|---|---|---|
| Read | Only queries data | View a shipment, list at-risk shipments |
| Generate | Creates an artifact without changing the operation | Generate a delay report |
| Mutate | Changes the operation | Propose a reroute |

Mutating actions are only recorded as **pending approval**. *Why:* in logistics, a model
error has a real cost; the final responsibility must be human.

### 2. If it can be computed, don't ask the LLM

Deciding which shipments an event affects (by location and distance) is done by a
**deterministic rule**, not by the model. The LLM comes in afterwards, to interpret the risk
and write recommendations. *Why:* a rule can be measured, tested, and explained; a model
can hallucinate a link that doesn't exist.

### 3. Structured, verifiable answers

Risk assessments come out in a fixed, validated format (risk level, reason, suggested
actions). If the model answers incorrectly, it is asked to fix it. *Why:* another system or
a person must be able to trust the shape of the answer, not just its text.

### 4. Everything external is untrusted

Events, documents, and tool results go through **security filters** before reaching the
model: prompt-injection detection, sensitive-data masking, and query validation. Every
action is recorded in an **audit log**. *Why:* a system connected to external sources is an
attack surface; security is designed in from the start, following the OWASP Top 10 for LLM
Applications.

### 5. Answers with sources

When the assistant cites a policy or contract, it states which document and section it
comes from. Beyond document search, the system builds a **graph of the operation** (ports,
routes, carriers, customers) to answer questions that require connecting several pieces of
data. *Why:* the analyst needs to be able to verify the answer before acting on it.

### 6. Provider independence

The system works with different models (Groq, Gemini, or a local model via Ollama) and
falls back to a backup provider if the primary one fails. *Why:* it avoids lock-in to a
single vendor, keeps costs under control, and allows running without a cloud connection.

### 7. Open standards for integration

Tools are exposed through **MCP (Model Context Protocol)**, so the same CargoSentinel can be
used from its own web chat, from Cursor, or from Claude Desktop. *Why:* capabilities are
built once and reused from any compatible client.

### 8. Measure, don't assume

The project includes test question sets with expected answers to evaluate document search,
multi-step questions, and chat routing. *Why:* without metrics there is no way to know
whether a change makes the system better or worse.

## How it works (overview)

```mermaid
flowchart LR
    event[External event<br/>hurricane, earthquake, closure] --> filter[Security filters]
    filter --> link[Link to shipments<br/>deterministic rule]
    db[(Operation<br/>shipments, routes, customers)] --> link
    link --> risk[Risk assessment<br/>LLM]
    docs[Policies, SLAs,<br/>contracts, runbooks] --> chat
    risk --> chat[Analyst chat]
    chat --> action{Proposed action}
    action -->|read / report| result[Answer with sources]
    action -->|change to the operation| approval[Pending human approval]
```

## Current status

| Capability | Status |
|---|---|
| Operations database with reproducible synthetic data (shipments, customers, routes, carriers, ports, incidents) | Working |
| Ingestion of real external events (NWS weather alerts, USGS earthquakes) | Working |
| Event-to-shipment linking and risk assessment with structured output | Working |
| Web chat that queries the operation in natural language | Working |
| 12 tools exposed via MCP, with risk levels and human approval | Working |
| Security layer: input/output filters and audit log | Working |
| Search over 16 internal documents and operation graph | Working |
| Short- and long-term conversation memory per user | Working |
| Automated tests and evaluation sets | Working |
| Evaluation results report | In development |
| Natural-language queries to the database (Text-to-SQL); the safety validator already exists | In development |
| Multi-step agent workflows (LangGraph) | Planned |
| Approval dashboard for pending actions | Planned |

> All project data (companies, shipments, contracts) is **synthetic**; no real data from any
> organization is used.

## Tech stack

Python 3.11, FastAPI, PostgreSQL with pgvector, SQLAlchemy and Alembic, Pydantic, MCP,
Docker, uv, and pytest.

## Running it

Requirements: Python 3.11+, [uv](https://docs.astral.sh/uv/), and Docker.

```powershell
uv sync
Copy-Item .env.example .env      # add your API keys
docker compose up -d
uv run alembic upgrade head

# Risk assessment demo from the terminal
uv run python -m cargosentinel.cli.demo

# Web chat at http://127.0.0.1:8000
uv run python -m cargosentinel.web.app
```

## Project structure

| Folder | Contents |
|---|---|
| `src/cargosentinel/services/` | Business logic: event linking and risk assessment |
| `src/cargosentinel/ingestion/` | Connectors for external event sources |
| `src/cargosentinel/tools/` | Tools the assistant can use, with their risk level |
| `src/cargosentinel/security/` | Security filters and audit log |
| `src/cargosentinel/knowledge/` | Document search and operation graph |
| `src/cargosentinel/memory/` | Conversation memory |
| `src/cargosentinel/mcp_layer/` | MCP server |
| `src/cargosentinel/web/` | Web chat |
| `src/cargosentinel/prompts/` | Versioned prompts |
| `data/docs/` | Synthetic internal documents |
| `evals/` | Evaluation sets |
| `tests/` | Automated tests |
