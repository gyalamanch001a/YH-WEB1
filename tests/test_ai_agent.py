import os
import pytest

from backend.ai_agent.agent import AIAgent, AgentTaskRequest, AgentConfig, AgentTaskResult
from backend.ai_agent.modules.perception import PerceptionModule, PerceptionOutput
from backend.ai_agent.modules.execution import ExecutionModule, ExecutionResult
from backend.ai_agent.modules.planning import PlanningModule, Plan, PlanStep
from backend.ai_agent.modules.reasoning import ReasoningModule, ReasoningOutput
from backend.ai_agent.modules.communication import CommunicationModule
from backend.ai_agent.modules.learning import LearningModule
from backend.ai_agent.modules.memory import LongTermMemory


class StaticPerception(PerceptionModule):
    async def perceive(self, entities):  # type: ignore[override]
        return PerceptionOutput(
            signals={
                "market_state": [
                    {
                        "ticker": "AAPL",
                        "rsi14": 28.5,
                        "atr14": 2.1,
                        "last_close": 257.0,
                        "prev_close": 255.5,
                    }
                ]
            },
            notes=["static context"],
        )


class StaticReasoning(ReasoningModule):
    async def analyze(self, goal, signals):  # type: ignore[override]
        return ReasoningOutput(
            insights=["AAPL shows oversold conditions."],
            rationale="deterministic rationale",
        )


class StaticPlanning(PlanningModule):
    def build_plan(self, goal, insights, entities):  # type: ignore[override]
        return Plan(
            steps=[
                PlanStep(
                    name="report",
                    description="produce report",
                    tool="llm_report",
                    payload={"goal": goal, "insights": insights},
                )
            ],
            summary="plan generated",
        )


class StaticExecution(ExecutionModule):
    async def run_step(self, name, tool, payload):  # type: ignore[override]
        return ExecutionResult(step=name, status="ok", output={"tool": tool, "payload": payload})


@pytest.fixture
def anyio_backend():
    return "asyncio"

@pytest.mark.anyio
async def test_agent_run_static_pipeline():
    agent = AIAgent(
        AgentConfig(max_steps=3),
        perception=StaticPerception(),
        reasoning=StaticReasoning(),
        planning=StaticPlanning(),
        execution=StaticExecution(),
        communication=CommunicationModule(),
        learning=LearningModule(LongTermMemory()),
    )
    request = AgentTaskRequest(goal="Analyze AAPL opportunities")
    result = await agent.run(request)
    assert result.goal == "Analyze AAPL opportunities"
    assert result.plan[0]["name"] == "report"
    assert result.actions[0]["output"]["tool"] == "llm_report"
    assert "AAPL" in result.summary

@pytest.mark.anyio
async def test_agent_endpoint(monkeypatch):
    os.environ["STOCK_REALTIME_DISABLE"] = "1"
    from backend import server

    class StubAgent:
        async def run(self, request):
            return AgentTaskResult(
                goal=request.goal,
                insights=["insight"],
                plan=[],
                actions=[],
                summary="done",
                monitoring=[],
                memory_written=0,
            )

    original_agent = server.AI_AGENT
    server.AI_AGENT = StubAgent()

    from fastapi.testclient import TestClient

    client = TestClient(server.app)
    resp = client.post("/api/agent/run", json={"goal": "Test"})
    assert resp.status_code == 200
    data = resp.json()
    assert data["goal"] == "Test"
    assert data["summary"] == "done"
    server.AI_AGENT = original_agent