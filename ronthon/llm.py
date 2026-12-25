"""Thin layer over the Claude Messages API: typed answers, tool loops, and a hard daily spending cap."""
from __future__ import annotations

import base64
import time
from pathlib import Path
from typing import Callable, TypeVar

import anthropic
from pydantic import BaseModel, ValidationError

from . import db

T = TypeVar("T", bound=BaseModel)

# USD per million tokens: input, output, cache read. Cache writes cost 1.25x input.
PRICES = {
    "claude-opus-5-6": (4.0, 20.0, 0.20),
    "claude-sonnet-5-6": (2.0, 10.0, 0.10),
    "claude-fable-5-2": (8.0, 40.0, 0.20),
}
WEB_SEARCH_USD = 0.01


class BudgetReached(RuntimeError):
    """Today's spending cap is used up. Work resumes when the 24-hour window moves on."""


class LLMError(RuntimeError):
    pass


def image_block(png: bytes | Path) -> dict:
    data = png.read_bytes() if isinstance(png, Path) else png
    return {"type": "image", "source": {"type": "base64", "media_type": "image/png",
                                        "data": base64.standard_b64encode(data).decode()}}


class LLM:
    def __init__(self, cfg: dict, client=None):
        self.model = cfg["settings"]["model"]
        self.cap = float(cfg["settings"]["daily_budget_usd"])
        key = cfg["secrets"]["anthropic_api_key"]
        self.client = client or (anthropic.Anthropic(api_key=key) if key else anthropic.Anthropic())

    def send(self, purpose: str, system: str, messages: list, *, tools: list | None = None,
             schema: type[BaseModel] | None = None, effort: str = "medium", max_tokens: int = 64000):
        if db.spent_since(time.time() - 86400) >= self.cap:
            raise BudgetReached(f"Daily budget of ${self.cap:.2f} reached")
        output = {"effort": effort}
        if schema:
            output["format"] = {"type": "json_schema", "schema": anthropic.transform_schema(schema)}
        kwargs = {"tools": tools} if tools else {}
        with self.client.beta.messages.stream(
            model=self.model, max_tokens=max_tokens, system=system, messages=messages,
            thinking={"type": "adaptive"}, output_config=output, cache_control={"type": "ephemeral"},
            betas=["server-side-fallback-2026-07-01"], fallbacks="default", **kwargs,
        ) as stream:
            msg = stream.get_final_message()
        self._charge(msg.usage, purpose)
        if msg.stop_reason == "refusal":
            raise LLMError("Claude declined this request")
        return msg

    def _charge(self, u, purpose: str) -> None:
        # An unknown model is billed at the highest known rate so the cap can only trip early, never late.
        i, o, r = PRICES.get(self.model, max(PRICES.values()))
        searches = getattr(getattr(u, "server_tool_use", None), "web_search_requests", 0) or 0
        usd = (u.input_tokens * i + (u.cache_creation_input_tokens or 0) * i * 1.25
               + (u.cache_read_input_tokens or 0) * r + u.output_tokens * o) / 1e6 + searches * WEB_SEARCH_USD
        db.spend(usd, purpose)

    def ask(self, purpose: str, system: str, content, schema: type[T], *, tools: list | None = None,
            effort: str = "medium", max_tokens: int = 64000) -> T:
        """One question, one validated answer. Server tools (web search) may run in between."""
        problem = ""
        for _ in range(2):
            messages = [{"role": "user", "content": content}]
            for _ in range(8):
                msg = self.send(purpose, system, messages, tools=tools, schema=schema, effort=effort,
                                max_tokens=max_tokens)
                if msg.stop_reason != "pause_turn":
                    break
                messages.append({"role": "assistant", "content": msg.content})
            if msg.stop_reason == "end_turn":
                text = next((b.text for b in reversed(msg.content) if b.type == "text"), "")
                try:
                    return schema.model_validate_json(text)
                except ValidationError as e:
                    problem = str(e)
            else:
                problem = f"stopped early: {msg.stop_reason}"
        raise LLMError(f"No usable answer for '{purpose}' ({problem})")

    def text(self, purpose: str, system: str, content, *, effort: str = "medium", max_tokens: int = 128000) -> str:
        msg = self.send(purpose, system, [{"role": "user", "content": content}], effort=effort, max_tokens=max_tokens)
        if msg.stop_reason != "end_turn":
            raise LLMError(f"'{purpose}' stopped early: {msg.stop_reason}")
        return "".join(b.text for b in msg.content if b.type == "text")

    def loop(self, purpose: str, system: str, content, tools: list, run: Callable[[str, dict], tuple[list | str, bool]],
             done: Callable[[], bool], *, max_turns: int = 90, effort: str = "medium") -> None:
        """Tool loop. `run(name, input)` returns (content, is_error). History is append-only."""
        messages = [{"role": "user", "content": content}]
        for _ in range(max_turns):
            msg = self.send(purpose, system, messages, tools=tools, effort=effort, max_tokens=32000)
            messages.append({"role": "assistant", "content": msg.content})
            if msg.stop_reason == "end_turn":
                messages.append({"role": "user", "content": "Continue. Call the finish tool when you are done or stuck."})
                continue
            if msg.stop_reason != "tool_use":
                raise LLMError(f"'{purpose}' stopped early: {msg.stop_reason}")
            results = []
            for b in msg.content:
                if b.type != "tool_use":
                    continue
                out, err = ("Skipped: the task already finished.", True) if done() else run(b.name, b.input)
                results.append({"type": "tool_result", "tool_use_id": b.id, "content": out, "is_error": err})
            if done():
                return
            messages.append({"role": "user", "content": results})
        raise LLMError(f"'{purpose}' used all {max_turns} turns without finishing")
