# AI Agent Architecture

This document describes the modular AI agent added to the trading research platform. The design mirrors the capability wheel in the reference image and breaks the agent down into composable subsystems that cooperate through well-defined interfaces.

## Capability flow chart

```mermaid
flowchart LR
    A[Input Processing<br/>Context Parsing]
    B[Perception<br/>Market & News Signals]
    C[Reasoning<br/>LLM & Heuristics]
    D[Planning<br/>Adaptive Strategy]
    E[Action Selection]
    F[Tool Usage<br/>Market APIs, Watchlist]
    G[Execution Engine]
    H[Monitoring]
    I[Learning]
    J[Short-Term Memory]
    K[Long-Term Memory]
    L[Communication<br/>Reports & UI]

    A --> J
    J --> B
    B --> C
    C --> D
    D --> E
    E --> F
    F --> G
    G --> L
    G --> H
    H --> I
    I --> K
    K --> D
    L --> J
    H --> J
```

## Subsystem overview

| Module | File | Responsibilities |
| --- | --- | --- |
| Input Processing | `backend/ai_agent/modules/input_processing.py` | Normalize raw task requests, extract entities (tickers, risk constraints). |
| Perception | `backend/ai_agent/modules/perception.py` | Gather market snapshots, news, and sentiment via `StockBridge`. |
| Reasoning | `backend/ai_agent/modules/reasoning.py` | Combine heuristics and LLM summaries to derive insights. |
| Planning | `backend/ai_agent/modules/planning.py` | Convert insights into ordered executable steps. |
| Execution | `backend/ai_agent/modules/execution.py` | Execute tools (market snapshot, LLM reports, watchlist sync). |
| Monitoring | `backend/ai_agent/modules/monitoring.py` | Track lifecycle events for observability. |
| Memory | `backend/ai_agent/modules/memory.py` | Maintain short-term and long-term memory streams. |
| Learning | `backend/ai_agent/modules/learning.py` | Reinforce successful outcomes into long-term memory. |
| Communication | `backend/ai_agent/modules/communication.py` | Generate user-facing summaries and payloads. |
| Stock Bridge | `backend/ai_agent/stock_bridge.py` | Facade around `StockService` and news search utilities. |

## Runtime orchestration

The orchestrator lives in `backend/ai_agent/agent.py` and exposes:

- `AgentTaskRequest`: Pydantic model for task inputs.
- `AgentTaskResult`: Structured response from the agent pipeline.
- `AIAgent.run(...)`: Asynchronous entry point that executes the full pipeline.

The FastAPI backend registers an endpoint at `POST /api/agent/run` (see `backend/server.py`) that accepts a JSON payload:

```json
{
  "goal": "Analyze AAPL opportunities",
  "context": {"portfolio": "growth"},
  "preferences": {"risk": "medium"}
}
```

and returns the structured result:

```json
{
  "goal": "Analyze AAPL opportunities",
  "insights": ["AAPL shows oversold conditions."],
  "plan": [{"name": "report", "tool": "llm_report", ...}],
  "actions": [{"step": "report", "status": "ok", ...}],
  "summary": "Goal: ...",
  "monitoring": [{"name": "task_received", "timestamp": "..."}],
  "memory_written": 3
}
```

## Extending the agent

1. **Add new tools** – implement additional branches in `ExecutionModule.run_step` and register them in `PlanningModule.build_plan`.
2. **Persist long-term memory** – swap `LongTermMemory` with a database-backed implementation without changing the rest of the pipeline.
3. **Integrate external LLMs** – pass a concrete `LLMProvider` (e.g., `OpenAILLM`) when instantiating `AIAgent` in `backend/server.py`.
4. **Custom telemetry** – consume monitoring events (`AgentTaskResult.monitoring`) for dashboards or alerting.

## Testing & development

- Unit tests live in `tests/test_ai_agent.py` and cover both the orchestrator pipeline and the FastAPI endpoint. Run them with:

```powershell
python -m pytest tests/test_ai_agent.py
```

- The agent gracefully handles missing external API keys (e.g., Bing News) by falling back to empty signals, ensuring local development without secrets.

## Relationship to the capability wheel

The new modules map directly to the diagram’s rings:

- **Perception, Input Processing, Context Understanding** → Input & Perception modules.
- **Reasoning, Logical Inference, Knowledge Base** → Reasoning module + memories.
- **Planning, Strategy, Goal Setting** → Planning module + plan summary.
- **Execution, Tool Usage, Action Selection** → Execution module and StockBridge.
- **Monitoring, Adaptation, Learning** → Monitoring, Learning, Memory modules.
- **Communication, Interaction, Output Generation** → Communication module and REST endpoint.

This structure keeps the system extensible while aligning with the conceptual model from the attachment.
