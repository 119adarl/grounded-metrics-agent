"""A scripted stand-in for the Messages API, used for tests and offline checks.

It sits at the HTTP layer (an httpx mock transport), so the real Anthropic SDK client
builds the request and parses the response. The "model turns" are hand-written; they
test the harness and its guardrails, and say nothing about how well a real model does.
"""

from __future__ import annotations

import json

import anthropic
import httpx2 as httpx


def _message(blocks: list[dict], index: int) -> dict:
    content = []
    for i, block in enumerate(blocks):
        if "tool" in block:
            content.append({"type": "tool_use", "id": f"toolu_{index:02d}{i:02d}", "name": block["tool"],
                            "input": block.get("input", {})})
        else:
            content.append({"type": "text", "text": block["text"]})
    stop = "tool_use" if any(b["type"] == "tool_use" for b in content) else "end_turn"
    return {
        "id": f"msg_scripted_{index:02d}", "type": "message", "role": "assistant", "model": "claude-opus-5-5",
        "content": content, "stop_reason": stop, "stop_sequence": None,
        "usage": {"input_tokens": 0, "output_tokens": 0},
    }


class ScriptedAPI:
    """Serves the given turns in order and keeps every request body for inspection."""

    def __init__(self, turns: list[list[dict]]) -> None:
        self.turns = list(turns)
        self.requests: list[dict] = []

    def _handle(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(json.loads(request.content))
        index = len(self.requests) - 1
        if index >= len(self.turns):
            return httpx.Response(400, json={"type": "error", "error": {
                "type": "invalid_request_error", "message": "script exhausted"}})
        return httpx.Response(200, json=_message(self.turns[index], index))

    def client(self) -> anthropic.Anthropic:
        return anthropic.Anthropic(api_key="scripted", max_retries=0,
                                   http_client=httpx.Client(transport=httpx.MockTransport(self._handle)))
