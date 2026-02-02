from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Dict, List


@dataclass
class CommunicationPacket:
    channel: str
    content: str
    metadata: Dict[str, Any]


class CommunicationModule:
    """Formats outputs for UI, logs, or downstream systems."""

    def format_summary(self, goal: str, plan_summary: str, insights: List[str], results: List[Dict[str, Any]]) -> CommunicationPacket:
        lines = [f"Goal: {goal}", f"Plan summary: {plan_summary}"]
        if insights:
            lines.append("Key insights:")
            for insight in insights:
                lines.append(f"- {insight}")
        if results:
            lines.append("Results:")
            for result in results:
                step_name = result.get("step")
                status = result.get("status")
                lines.append(f"  • {step_name}: {status}")
        return CommunicationPacket(channel="console", content="\n".join(lines), metadata={"insights": insights})
