"""Modular AI agent package encapsulating perception, reasoning, planning, execution,
communication, memory, and learning capabilities.

Compatible with FastAPI backend via `backend.server` endpoints.
"""

from .agent import AIAgent, AgentConfig, AgentTaskRequest, AgentTaskResult

__all__ = [
    "AIAgent",
    "AgentConfig",
    "AgentTaskRequest",
    "AgentTaskResult",
]
