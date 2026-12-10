"""Free local models through Ollama (https://ollama.com). No API key, no bill.

    ollama pull qwen3:8b
    meeseeks summon "your goal" --brain ollama --model qwen3:8b

Uses Ollama's structured outputs, so the model must answer in the exact JSON
shape the engine asks for. Needs only the standard library.
"""
from __future__ import annotations

import asyncio
import json
import os
import urllib.error
import urllib.request

from .brain import Brain, BrainError

DEFAULT_MODEL = "qwen3:8b"


class OllamaBrain(Brain):
    """A model served by a local (or remote) Ollama server.

    ``think``: "auto" turns the model's reasoning on only when a Meeseek is in pain
    (effort high or above), True/False forces it. Models without a thinking mode
    are detected and simply run without it.
    """

    def __init__(self, model: str = DEFAULT_MODEL, host: str | None = None, think: str | bool = "auto",
                 timeout: float = 600, num_ctx: int = 16384):
        host = host or os.environ.get("OLLAMA_HOST") or "http://localhost:11434"
        if not host.startswith(("http://", "https://")):
            host = "http://" + host
        self.url = host.rstrip("/") + "/api/chat"
        self.model = model
        self.thinking = think  # not self.think: that's the method
        self.timeout = timeout
        self.num_ctx = num_ctx
        self._can_think = True

    async def think(self, *, system: str, prompt: str, schema: dict, effort: str) -> dict:
        return await asyncio.to_thread(self._call, system, prompt, schema, effort)

    def _call(self, system: str, prompt: str, schema: dict, effort: str) -> dict:
        think = self.thinking if isinstance(self.thinking, bool) else effort in ("high", "xhigh", "max")
        body = {
            "model": self.model,
            "messages": [{"role": "system", "content": system}, {"role": "user", "content": prompt}],
            "format": schema,
            "stream": False,
            "options": {"temperature": 0.4, "num_ctx": self.num_ctx},
        }
        if self._can_think:
            body["think"] = think
        try:
            data = self._post(body)
        except BrainError as e:
            if "think" in body and "does not support thinking" in str(e):
                self._can_think = False
                body.pop("think")
                data = self._post(body)
            else:
                raise
        text = (data.get("message") or {}).get("content", "")
        try:
            out = json.loads(text)
        except json.JSONDecodeError as e:
            raise BrainError(f"{self.model} returned invalid JSON: {text[:200]}") from e
        if not isinstance(out, dict):
            raise BrainError(f"{self.model} returned {type(out).__name__}, expected an object")
        return out

    def _post(self, body: dict) -> dict:
        req = urllib.request.Request(self.url, data=json.dumps(body).encode(), method="POST",
                                     headers={"Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as resp:  # noqa: S310 - user-chosen host
                return json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as e:
            detail = e.read().decode("utf-8", "replace")
            try:
                detail = json.loads(detail).get("error", detail)
            except ValueError:
                pass
            if e.code == 404 or "not found" in detail:
                raise BrainError(f"Ollama has no model '{self.model}'. Run: ollama pull {self.model}", fatal=True) from e
            raise BrainError(f"Ollama error {e.code}: {detail}") from e
        except urllib.error.URLError as e:
            raise BrainError(
                f"Can't reach Ollama at {self.url} ({e.reason}). Install it from https://ollama.com "
                "and make sure it's running.", fatal=True) from e
        except TimeoutError as e:
            raise BrainError(f"Ollama took longer than {self.timeout:.0f}s") from e
