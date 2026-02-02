from __future__ import annotations

from abc import ABC, abstractmethod
from typing import List, Optional


class LLMProvider(ABC):
    """Abstract provider interface for chat completions and short summarization."""

    @abstractmethod
    async def chat(self, system: str, user: str, temperature: float = 0.3) -> str:
        ...

    @abstractmethod
    async def summarize(self, prompt: str, temperature: float = 0.2) -> Optional[str]:
        ...


class MockLLM(LLMProvider):
    async def chat(self, system: str, user: str, temperature: float = 0.3) -> str:
        return (
            "This is a mock response. Provide an OPENAI_API_KEY to enable real answers.\n\n"
            f"User asked: {user[:200]}"
        )

    async def summarize(self, prompt: str, temperature: float = 0.2) -> Optional[str]:
        # Return first lines from prompt as a stub summary
        return "\n".join([l.strip() for l in prompt.splitlines() if l.strip()][:3])


try:
    from openai import AsyncOpenAI  # type: ignore
except Exception:  # pragma: no cover
    AsyncOpenAI = None


class OpenAILLM(LLMProvider):
    def __init__(self, api_key: str, model: str = "gpt-4o-mini") -> None:
        if AsyncOpenAI is None:
            raise RuntimeError("openai package not installed")
        self._client = AsyncOpenAI(api_key=api_key)
        self._model = model

    async def chat(self, system: str, user: str, temperature: float = 0.3) -> str:
        completion = await self._client.chat.completions.create(
            model=self._model,
            messages=[
                {"role": "system", "content": system},
                {"role": "user", "content": user},
            ],
            temperature=temperature,
        )
        return completion.choices[0].message.content.strip()

    async def summarize(self, prompt: str, temperature: float = 0.2) -> Optional[str]:
        completion = await self._client.chat.completions.create(
            model=self._model,
            messages=[
                {"role": "system", "content": "You write crisp, helpful summaries."},
                {"role": "user", "content": prompt},
            ],
            temperature=temperature,
        )
        return completion.choices[0].message.content.strip()
