from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Dict, List, Optional

from pydantic import BaseModel

from .modules.communication import CommunicationModule
from .modules.execution import ExecutionModule, ExecutionResult
from .modules.input_processing import InputProcessor
from .modules.learning import LearningModule
from .modules.memory import LongTermMemory, MemoryRecord, ShortTermMemory
from .modules.monitoring import MonitoringModule
from .modules.perception import PerceptionModule
from .modules.planning import Plan, PlanningModule
from .modules.reasoning import ReasoningModule


@dataclass
class AgentConfig:
    enable_learning: bool = True
    enable_monitoring: bool = True
    max_steps: int = 6


class AgentTaskRequest(BaseModel):
    goal: str
    context: Dict[str, Any] | None = None
    preferences: Dict[str, Any] | None = None


class AgentTaskResult(BaseModel):
    goal: str
    insights: List[str]
    plan: List[Dict[str, Any]]
    actions: List[Dict[str, Any]]
    summary: str
    monitoring: List[Dict[str, Any]]
    memory_written: int


class AIAgent:
    """High-level orchestration aligning with the capability wheel."""

    def __init__(
        self,
        config: Optional[AgentConfig] = None,
        *,
        input_processor: Optional[InputProcessor] = None,
        perception: Optional[PerceptionModule] = None,
        reasoning: Optional[ReasoningModule] = None,
        planning: Optional[PlanningModule] = None,
        execution: Optional[ExecutionModule] = None,
        communication: Optional[CommunicationModule] = None,
        short_term_memory: Optional[ShortTermMemory] = None,
        long_term_memory: Optional[LongTermMemory] = None,
        learning: Optional[LearningModule] = None,
        monitoring: Optional[MonitoringModule] = None,
    ) -> None:
        self._config = config or AgentConfig()
        self._input = input_processor or InputProcessor()
        self._long_term = long_term_memory or LongTermMemory()
        self._short_term = short_term_memory or ShortTermMemory()
        self._perception = perception or PerceptionModule()
        self._reasoning = reasoning or ReasoningModule()
        self._planning = planning or PlanningModule()
        self._execution = execution or ExecutionModule()
        self._communication = communication or CommunicationModule()
        self._learning = learning or LearningModule(self._long_term)
        self._monitoring = monitoring or MonitoringModule()

    async def run(self, request: AgentTaskRequest) -> AgentTaskResult:
        self._monitoring.log("task_received", {"goal": request.goal})
        payload = self._input.normalize(request.model_dump())
        self._short_term.add(MemoryRecord(event="input", data=payload.raw, tags=["input"]))

        perception = await self._perception.perceive(payload.entities)
        self._monitoring.log("perception_complete", {"signals": list(perception.signals.keys())})
        self._short_term.add(MemoryRecord(event="perception", data=perception.signals, tags=["perception"]))

        reasoning = await self._reasoning.analyze(payload.goal, perception.signals)
        self._monitoring.log("reasoning_complete", {"insights": reasoning.insights})
        self._short_term.add(MemoryRecord(event="reasoning", data={"insights": reasoning.insights}, tags=["reasoning"]))

        plan = self._planning.build_plan(payload.goal, reasoning.insights, payload.entities)
        self._monitoring.log("plan_created", {"steps": [s.name for s in plan.steps]})
        self._short_term.add(MemoryRecord(event="plan", data={"steps": [s.name for s in plan.steps]}, tags=["plan"]))

        actions = await self._execute_plan(plan)
        summary_packet = self._communication.format_summary(
            goal=payload.goal,
            plan_summary=plan.summary,
            insights=reasoning.insights,
            results=[action.__dict__ for action in actions],
        )
        self._monitoring.log("communication_prepared", {"channel": summary_packet.channel})

        if self._config.enable_learning:
            self._learning.reinforce(payload.goal, {"summary": summary_packet.content})

        monitoring_payload = [
            {"name": event.name, "payload": event.payload, "timestamp": event.timestamp.isoformat()} for event in self._monitoring.flush()
        ]
        return AgentTaskResult(
            goal=payload.goal,
            insights=reasoning.insights,
            plan=[{"name": s.name, "tool": s.tool, "description": s.description, "payload": s.payload} for s in plan.steps],
            actions=[action.__dict__ for action in actions],
            summary=summary_packet.content,
            monitoring=monitoring_payload,
            memory_written=len(self._long_term.latest(5)),
        )

    async def _execute_plan(self, plan: Plan) -> List[ExecutionResult]:
        results: List[ExecutionResult] = []
        for index, step in enumerate(plan.steps):
            if index >= self._config.max_steps:
                break
            result = await self._execution.run_step(step.name, step.tool, step.payload)
            results.append(result)
            self._short_term.add(
                MemoryRecord(event=f"action:{step.name}", data=result.output, tags=["action", step.name])
            )
        return results
