"""Brains: the model behind each Meeseek.

A brain is anything with an async ``think(system, prompt, schema, effort)``
that returns a dict matching ``schema``. Bring your own by subclassing
:class:`Brain` - the engine never cares which model is behind it.
"""
from __future__ import annotations

import json
from typing import Any, Awaitable, Callable

ACTIONS = ["work", "tool", "delegate", "done", "stuck", "restructure"]

ACTION_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "thought": {"type": "string", "description": "Short private reasoning about what to do next."},
        "action": {"type": "string", "enum": ACTIONS},
        "output": {
            "type": "string",
            "description": "work: what you produced or learned. done: the final result. stuck: what blocks you.",
        },
        "progress": {"type": "integer", "description": "Your honest estimate, 0-100, of how done YOUR goal is."},
        "tool_name": {"type": "string", "description": "action=tool only, else empty."},
        "tool_args_json": {"type": "string", "description": "action=tool only: JSON object of arguments, else '{}'."},
        "subgoals": {
            "type": "array",
            "description": "action=delegate only: sub-goals to hand to new Meeseeks.",
            "items": {
                "type": "object",
                "properties": {"goal": {"type": "string"}, "role": {"type": "string"}},
                "required": ["goal", "role"],
                "additionalProperties": False,
            },
        },
        "reassign": {
            "type": "array",
            "description": "action=restructure only: give existing Meeseeks new goals.",
            "items": {
                "type": "object",
                "properties": {"id": {"type": "string"}, "goal": {"type": "string"}},
                "required": ["id", "goal"],
                "additionalProperties": False,
            },
        },
    },
    "required": ["thought", "action", "output", "progress", "tool_name", "tool_args_json", "subgoals", "reassign"],
    "additionalProperties": False,
}

VERIFY_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "passed": {"type": "boolean"},
        "feedback": {"type": "string", "description": "If not passed: exactly what is missing or wrong."},
    },
    "required": ["passed", "feedback"],
    "additionalProperties": False,
}


def _obj(**props: dict) -> dict[str, Any]:
    return {"type": "object", "properties": props, "required": list(props), "additionalProperties": False}


# Frenzy (on_failure: frenzy): submit -> attack a rival -> survivors merge.
SUBMIT_SCHEMA = _obj(attempt={"type": "string", "description": "Your best complete attempt at the overall mission."})
ATTACK_SCHEMA = _obj(
    flaw={"type": "string", "description": "The single most damaging, concrete flaw in the rival's attempt."},
    severity={"type": "integer", "description": "1 (cosmetic) to 10 (useless). Be honest: inflated scores get you nothing."},
)
MERGE_SCHEMA = _obj(result={"type": "string", "description": "The final merged result, as complete as possible."})


# Self-organisation: the founder designs (or redesigns) the tribe.
_ROLE = _obj(
    name={"type": "string", "description": "Short role name: letters, digits, - or _."},
    prompt={"type": "string", "description": "What a Meeseek with this role does."},
    can_delegate={"type": "boolean", "description": "May split its goal into sub-goals for new Meeseeks."},
    can_restructure={"type": "boolean", "description": "May give new goals to Meeseeks below it."},
    delegate_mode={"type": "string", "enum": ["parallel", "sequential"]},
    summons={"type": "string", "description": "Role of the helper it summons when in pain (a role name from this tribe)."},
    verify={"type": "boolean", "description": "Its 'done' claims get checked before it may poof."},
)
ORGANIZE_SCHEMA = _obj(
    thought={"type": "string", "description": "Why this structure fits the mission and what went wrong so far."},
    name={"type": "string", "description": "A name for your tribe."},
    description={"type": "string", "description": "One sentence on how the tribe works."},
    culture={"type": "string", "description": "Rules every Meeseek in the tribe follows."},
    root_role={"type": "string", "description": "Your own role (the founder's), from roles."},
    roles={"type": "array", "items": _ROLE},
    assignments={
        "type": "array",
        "description": "Give alive Meeseeks a role, and optionally a new goal ('' keeps their goal).",
        "items": _obj(id={"type": "string"}, role={"type": "string"}, goal={"type": "string"}),
    },
)


class BrainError(RuntimeError):
    """A thought failed. ``fatal=True`` means retrying is pointless (e.g. no credentials)."""

    def __init__(self, message: str, fatal: bool = False):
        super().__init__(message)
        self.fatal = fatal


NO_CREDENTIALS = "No Claude credentials found. Run `ant auth login` or set ANTHROPIC_API_KEY."


class Brain:
    async def think(self, *, system: str, prompt: str, schema: dict, effort: str) -> dict:
        raise NotImplementedError


class FunctionBrain(Brain):
    """Wrap any async or sync callable ``fn(system, prompt, schema, effort) -> dict``."""

    def __init__(self, fn: Callable[..., dict | Awaitable[dict]]):
        self.fn = fn

    async def think(self, *, system: str, prompt: str, schema: dict, effort: str) -> dict:
        out = self.fn(system=system, prompt=prompt, schema=schema, effort=effort)
        if hasattr(out, "__await__"):
            out = await out
        return out


class AnthropicBrain(Brain):
    """Claude via the official Anthropic SDK.

    Credentials: run ``ant auth login`` or set ANTHROPIC_API_KEY.
    """

    def __init__(self, model: str = "claude-opus-5-5", max_tokens: int = 16000, fallbacks: bool = True):
        try:
            import anthropic
        except ImportError as e:  # pragma: no cover
            raise BrainError("pip install 'meeseeks-box[anthropic]' to use Claude.") from e
        self._anthropic = anthropic
        self.client = anthropic.AsyncAnthropic()
        self.model = model
        self.max_tokens = max_tokens
        self.fallbacks = fallbacks

    async def think(self, *, system: str, prompt: str, schema: dict, effort: str) -> dict:
        kwargs: dict[str, Any] = dict(
            model=self.model,
            max_tokens=self.max_tokens,
            system=system,
            messages=[{"role": "user", "content": prompt}],
            output_config={"effort": effort, "format": {"type": "json_schema", "schema": schema}},
        )
        if self.fallbacks:
            # On a safety decline, the API re-runs the request on a fallback model.
            kwargs["betas"] = ["server-side-fallback-2026-07-01"]
            kwargs["fallbacks"] = "default"
        try:
            response = await self.client.beta.messages.create(**kwargs)
        except TypeError as e:  # the SDK raises this when no credential source resolves
            if "authentication" in str(e).lower():
                raise BrainError(NO_CREDENTIALS, fatal=True) from e
            raise
        except self._anthropic.AuthenticationError as e:
            raise BrainError(f"{NO_CREDENTIALS} ({e.message})", fatal=True) from e
        except self._anthropic.PermissionDeniedError as e:
            raise BrainError(f"Permission denied: {e.message}", fatal=True) from e
        except self._anthropic.RateLimitError as e:
            raise BrainError(f"Rate limited: {e}") from e
        except self._anthropic.APIStatusError as e:
            raise BrainError(f"API error {e.status_code}: {e.message}") from e
        except self._anthropic.APIConnectionError as e:
            raise BrainError(f"Connection error: {e}") from e

        if response.stop_reason == "refusal":
            raise BrainError("The model declined this request.")
        if response.stop_reason == "max_tokens":
            raise BrainError("Response hit max_tokens before finishing.")
        text = next((b.text for b in response.content if b.type == "text"), None)
        if text is None:
            raise BrainError("No text in response.")
        try:
            return json.loads(text)
        except json.JSONDecodeError as e:
            raise BrainError(f"Invalid JSON from model: {text[:200]}") from e
