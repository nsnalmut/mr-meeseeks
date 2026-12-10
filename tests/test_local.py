import asyncio
import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

from meeseeks import Box, BrainError, FunctionBrain, OllamaBrain, Tribe
from meeseeks.box import _int


class FakeOllama(BaseHTTPRequestHandler):
    reply: dict = {}
    seen: list = []
    status = 200
    no_think = False

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        FakeOllama.seen.append(body)
        if FakeOllama.no_think and "think" in body:
            return self._send(400, {"error": f'"{body["model"]}" does not support thinking'})
        if FakeOllama.status != 200:
            return self._send(FakeOllama.status, {"error": f'model "{body["model"]}" not found, try pulling it first'})
        self._send(200, {"message": {"role": "assistant", "content": json.dumps(FakeOllama.reply)}})

    def _send(self, code, data):
        raw = json.dumps(data).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def log_message(self, *a):
        pass


@pytest.fixture
def server():
    FakeOllama.seen, FakeOllama.status, FakeOllama.no_think = [], 200, False
    srv = HTTPServer(("127.0.0.1", 0), FakeOllama)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{srv.server_port}"
    srv.shutdown()


def think(brain, effort="medium"):
    return asyncio.run(brain.think(system="s", prompt="p", schema={"type": "object"}, effort=effort))


def test_sends_schema_and_parses_reply(server):
    FakeOllama.reply = {"passed": True, "feedback": ""}
    out = think(OllamaBrain(model="m", host=server))
    assert out == {"passed": True, "feedback": ""}
    sent = FakeOllama.seen[0]
    assert sent["format"] == {"type": "object"} and sent["stream"] is False and sent["think"] is False


def test_thinks_harder_in_pain_and_survives_models_without_thinking(server):
    FakeOllama.reply = {"ok": 1}
    b = OllamaBrain(model="m", host=server)
    think(b, effort="high")
    assert FakeOllama.seen[-1]["think"] is True
    FakeOllama.no_think = True
    assert think(b, effort="high") == {"ok": 1}
    assert "think" not in FakeOllama.seen[-1]


def test_missing_model_is_fatal_with_pull_hint(server):
    FakeOllama.status = 404
    with pytest.raises(BrainError) as e:
        think(OllamaBrain(model="nope", host=server))
    assert e.value.fatal and "ollama pull nope" in str(e.value)


def test_unreachable_server_is_fatal():
    with pytest.raises(BrainError) as e:
        think(OllamaBrain(host="http://127.0.0.1:1", timeout=3))
    assert e.value.fatal and "ollama.com" in str(e.value)


def test_progress_parsing_is_forgiving():
    assert [_int(v) for v in (50, "50", "50%", 0.5, None, "lots")] == [50, 50, 50, 50, 0, 0]


def test_messy_small_model_output_does_not_crash(tmp_path):
    replies = iter([
        {"action": "DELEGATE", "subgoals": ["not a dict", {"goal": ""}, {"goal": "real part", "role": "??"}]},
        {"action": "tool", "tool_name": "write_file", "tool_args_json": {"path": "a.txt", "content": "hi"}},
        {"action": "done", "output": "ok", "progress": "100%"},
    ] + [{"action": "done", "output": "ok", "progress": "100%"}] * 20)

    def fn(system, prompt, schema, effort):
        if "passed" in schema["properties"]:
            return {"passed": True, "feedback": ""}
        return next(replies)

    tribe = Tribe.load("hierarchy")
    result = Box(tribe, FunctionBrain(fn), workspace=tmp_path).summon("x")
    assert result.success
    assert sum(e.kind == "summon" for e in result.events) == 2  # root + the one valid sub-goal
