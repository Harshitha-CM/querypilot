"""Thin LLM interface so the agent loop is provider-agnostic and testable without network access."""
from __future__ import annotations
import os
from dataclasses import dataclass, field


@dataclass
class LLMResponse:
    content: list[dict]            # blocks: {"type":"text","text":..} | {"type":"tool_use","id","name","input"}
    input_tokens: int = 0
    output_tokens: int = 0


class AnthropicLLM:
    def __init__(self, model: str | None = None, client=None) -> None:
        if client is None:
            import anthropic
            client = anthropic.Anthropic()
        self.client = client
        self.model = model or os.getenv("QP_MODEL", "claude-haiku-5-5")

    def complete(self, system: str, messages: list[dict], tools: list[dict] | None = None, max_tokens: int = 1500) -> LLMResponse:
        kw = {"tools": tools} if tools else {}
        r = self.client.messages.create(model=self.model, max_tokens=max_tokens, system=system, messages=messages, **kw)
        blocks = []
        for b in r.content:
            if b.type == "text":
                blocks.append({"type": "text", "text": b.text})
            elif b.type == "tool_use":
                blocks.append({"type": "tool_use", "id": b.id, "name": b.name, "input": dict(b.input)})
        return LLMResponse(blocks, r.usage.input_tokens, r.usage.output_tokens)


@dataclass
class ScriptedLLM:
    """Replays a fixed script of responses. Used for tests and the offline demo (no model is called)."""
    script: list[list[dict]]
    calls: int = field(default=0, init=False)
    seen: list[list[dict]] = field(default_factory=list, init=False)

    def complete(self, system: str, messages: list[dict], tools=None, max_tokens: int = 1500) -> LLMResponse:
        self.seen.append(messages)
        if self.calls >= len(self.script):
            return LLMResponse([{"type": "text", "text": "(script exhausted)"}])
        out = self.script[self.calls]
        self.calls += 1
        return LLMResponse(out)  # no tokens: nothing was sent to a model


def tool_call(id_: str, name: str, **inp) -> dict:
    return {"type": "tool_use", "id": id_, "name": name, "input": inp}


def text(t: str) -> dict:
    return {"type": "text", "text": t}


# Prices are USD per 1M tokens. Set QP_PRICE_IN / QP_PRICE_OUT from your model's pricing page; defaults to 0 (cost not reported).
def cost_usd(input_tokens: int, output_tokens: int) -> float:
    pin, pout = float(os.getenv("QP_PRICE_IN", "0")), float(os.getenv("QP_PRICE_OUT", "0"))
    return (input_tokens * pin + output_tokens * pout) / 1_000_000
