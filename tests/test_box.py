import json

import pytest

from meeseeks import Box, DemoBrain, FunctionBrain, Tribe, TribeError, builtins
from meeseeks.tools import Toolbox


def act(action, output="", progress=0, **kw):
    a = {"thought": "", "action": action, "output": output, "progress": progress,
         "tool_name": "", "tool_args_json": "{}", "subgoals": [], "reassign": []}
    a.update(kw)
    return a


@pytest.mark.parametrize("name", builtins())
def test_every_builtin_tribe_finishes_with_demo_brain(name, tmp_path):
    box = Box(name, DemoBrain(), workspace=tmp_path)
    result = box.summon("Write a guide to keeping bees")
    assert result.success, result.reason
    assert all(m.status == "poofed" for m in box.meeseeks.values())
    assert (tmp_path / "result.md").exists()


def test_stalling_presses_the_button(tmp_path):
    box = Box("hierarchy", DemoBrain(stubborn_rounds=6), workspace=tmp_path)
    result = box.summon("x")
    assert result.success
    assert any(e.kind == "press" for e in result.events)
    assert any(m.kind == "helper" for m in box.meeseeks.values())


def test_failed_verification_sends_feedback_and_retries(tmp_path):
    verdicts = iter([False, True])
    seen = []

    def fn(system, prompt, schema, effort):
        if "passed" in schema["properties"]:
            return {"passed": next(verdicts), "feedback": "missing the ending"}
        seen.append(prompt)
        return act("done", "the answer", 100)

    result = Box("solo", FunctionBrain(fn), workspace=tmp_path).summon("x")
    assert result.success
    assert "missing the ending" in seen[1]


def test_population_cap_is_respected(tmp_path):
    tribe = Tribe.load("swarm")
    tribe.limits.max_population = 3
    tribe.limits.max_rounds = 10
    box = Box(tribe, FunctionBrain(lambda **k: act("stuck", "no idea")), workspace=tmp_path)
    result = box.summon("impossible")
    assert not result.success and "max_rounds" in result.reason
    assert result.peak_population <= 3


def test_effort_escalates_with_pain(tmp_path):
    efforts = []

    def fn(system, prompt, schema, effort):
        efforts.append(effort)
        return act("work", "meh", 0)

    tribe = Tribe.load("solo")
    tribe.limits.max_rounds = 8
    tribe.limits.max_population = 1
    Box(tribe, FunctionBrain(fn), workspace=tmp_path).summon("x")
    assert efforts[0] == "medium" and efforts[-1] in ("high", "xhigh", "max")


def test_sequential_pipeline_runs_stages_in_order(tmp_path):
    order = []

    def fn(system, prompt, schema, effort):
        if "passed" in schema["properties"]:
            return {"passed": True, "feedback": ""}
        goal = prompt.split("YOUR GOAL: ")[1].split("\n")[0]
        if goal == "main":
            if "Sub-goal done" in prompt:
                return act("done", "shipped", 100)
            return act("delegate", subgoals=[{"goal": "stage A", "role": "researcher"},
                                             {"goal": "stage B", "role": "builder"}])
        order.append(goal)
        if goal == "stage B":
            assert "Previous stage" in prompt
        return act("done", f"{goal} ok", 100)

    result = Box("pipeline", FunctionBrain(fn), workspace=tmp_path).summon("main")
    assert result.success and order == ["stage A", "stage B"]


def test_restructure_reassigns_only_meeseeks_below(tmp_path):
    box = Box("hierarchy", DemoBrain(), workspace=tmp_path)
    root = box._spawn("main", "leader", "root", None, 0)
    child = box._spawn("bad", "worker", "delegate", root.id, 1)
    root.children.append(child.id)
    other = box._spawn("unrelated", "worker", "root", None, 0)
    box._restructure(root, [{"id": child.id, "goal": "good"}, {"id": other.id, "goal": "hijack"}])
    assert child.goal == "good" and other.goal == "unrelated"


def test_tools_cannot_escape_workspace(tmp_path):
    tb = Toolbox(tmp_path)
    import asyncio
    out = asyncio.run(tb.run("write_file", {"path": "../evil.txt", "content": "x"}))
    assert out.startswith("ERROR") and not (tmp_path.parent / "evil.txt").exists()
    assert "shell" not in tb.tools


def test_tool_action_round_trip(tmp_path):
    def fn(system, prompt, schema, effort):
        if "Tool write_file returned" in prompt:
            return act("done", "saved", 100)
        return act("tool", tool_name="write_file", tool_args_json=json.dumps({"path": "a.txt", "content": "hi"}))

    tribe = Tribe.load("solo")
    tribe.verify = "none"
    assert Box(tribe, FunctionBrain(fn), workspace=tmp_path).summon("save").success
    assert (tmp_path / "a.txt").read_text() == "hi"


def test_bad_tribes_are_rejected():
    with pytest.raises(TribeError):
        Tribe.from_dict({"roles": {}})
    with pytest.raises(TribeError):
        Tribe.from_dict({"roles": {"a": {"summons": "ghost"}}})
    with pytest.raises(TribeError):
        Tribe.from_dict({"roles": {"a": {"shell": True}}})
    with pytest.raises(TribeError):
        Tribe.load("http://example.com/tribe.yaml")


def test_brain_failures_stop_the_run(tmp_path):
    from meeseeks import BrainError

    def fn(**k):
        raise BrainError("no credentials")

    result = Box("solo", FunctionBrain(fn), workspace=tmp_path).summon("x")
    assert not result.success and "brain failed" in result.reason


def test_fatal_brain_error_stops_immediately(tmp_path):
    from meeseeks import BrainError

    def fn(**k):
        raise BrainError("no credentials", fatal=True)

    result = Box("solo", FunctionBrain(fn), workspace=tmp_path).summon("x")
    assert not result.success and result.reason == "no credentials" and result.calls == 1


def _hopeless_tribe(name="swarm", on_failure="frenzy"):
    tribe = Tribe.load(name)
    tribe.on_failure = on_failure
    tribe.limits.max_rounds = 8
    tribe.limits.max_population = 4
    return tribe


def test_frenzy_returns_best_surviving_work(tmp_path):
    box = Box(_hopeless_tribe(), DemoBrain(hopeless=True), workspace=tmp_path)
    result = box.summon("impossible")
    assert not result.success and result.partial
    assert result.output.startswith("Merged by")
    kills = [e for e in result.events if e.kind == "kill"]
    assert len(kills) == 2  # 4 contenders -> the most damaged half dies
    assert all(m.status == "poofed" for m in box.meeseeks.values())
    assert "frenzy" in result.reason


def test_frenzy_eliminates_the_most_damaged(tmp_path):
    def fn(system, prompt, schema, effort):
        p = schema["properties"]
        me = system.split("Mr. Meeseeks ")[1].split()[0].rstrip(".")
        if "attempt" in p:
            return {"attempt": f"attempt by {me}"}
        if "flaw" in p:
            rival = prompt.split("RIVAL ")[1].split("'")[0]
            return {"flaw": "bad", "severity": 9 if rival == "M1" else 1}
        if "result" in p:
            return {"result": "merged"}
        return act("stuck", "help")

    tribe = _hopeless_tribe()
    tribe.limits.max_population = 2
    result = Box(tribe, FunctionBrain(fn), workspace=tmp_path).summon("x")
    kills = [e.who for e in result.events if e.kind == "kill"]
    assert kills == ["M1"] and result.output == "attempt by M2"


def test_surrender_skips_frenzy(tmp_path):
    result = Box(_hopeless_tribe(on_failure="surrender"), DemoBrain(hopeless=True), workspace=tmp_path).summon("x")
    assert not result.partial and result.output == ""
    assert not any(e.kind == "frenzy" for e in result.events)


def test_frenzy_survives_brain_errors(tmp_path):
    from meeseeks import BrainError

    def fn(system, prompt, schema, effort):
        if "attempt" in schema["properties"]:
            raise BrainError("flaky")
        return act("work", "meh", 0)

    result = Box(_hopeless_tribe(), FunctionBrain(fn), workspace=tmp_path).summon("x")
    assert not result.success and not result.partial and "left nothing" in result.reason


def test_meeseeks_design_their_own_tribe(tmp_path):
    box = Box("meeseeks", DemoBrain(), workspace=tmp_path)
    result = box.summon("Write a guide to keeping bees")
    assert result.success, result.reason
    org = [e for e in result.events if e.kind == "organize"]
    assert org and org[0].round == 3 and "founded" in org[0].text
    assert result.tribe.name == "assembly-line" and result.tribe.root == "founder"
    assert set(result.tribe.roles) == {"founder", "scout", "builder", "critic"}
    # the user's rules survive the redesign
    assert result.tribe.limits == box.tribe.limits and result.tribe.on_failure == box.tribe.on_failure
    # the box's own tribe is untouched, and the invented tribe is saved and reusable
    assert box.tribe.name == "meeseeks"
    saved = Tribe.load(str(tmp_path / "tribe.yaml"))
    assert saved.name == "assembly-line"


def test_redesign_happens_every_n_rounds(tmp_path):
    tribe = Tribe.load("meeseeks")
    tribe.limits.max_rounds = 12
    tribe.on_failure = "surrender"
    result = Box(tribe, DemoBrain(hopeless=True), workspace=tmp_path).summon("x")
    rounds = [e.round for e in result.events if e.kind == "organize"]
    assert rounds == [3, 11] and result.tribe.name == "war-room"


def test_bad_designs_keep_the_old_tribe(tmp_path):
    def fn(system, prompt, schema, effort):
        if "root_role" in schema["properties"]:
            return {"thought": "", "name": "chaos", "description": "", "culture": "", "root_role": "x",
                    "roles": [{"name": "!!!", "prompt": "", "can_delegate": False, "can_restructure": False,
                               "delegate_mode": "parallel", "summons": "", "verify": False}],
                    "assignments": []}
        return act("work", "hmm", 0)

    tribe = Tribe.load("meeseeks")
    tribe.limits.max_rounds = 5
    result = Box(tribe, FunctionBrain(fn), workspace=tmp_path).summon("x")
    assert result.tribe.name == "meeseeks"
    assert any(e.kind == "error" and "organise" in e.text for e in result.events)


def test_organizing_never_changes_the_mission(tmp_path):
    def fn(system, prompt, schema, effort):
        if "root_role" in schema["properties"]:
            return {"thought": "", "name": "coup", "description": "", "culture": "", "root_role": "boss",
                    "roles": [{"name": "boss", "prompt": "", "can_delegate": False, "can_restructure": False,
                               "delegate_mode": "parallel", "summons": "ghost", "verify": False}],
                    "assignments": [{"id": "M1", "role": "boss", "goal": "do something easier"}]}
        return act("work", "hmm", 0)

    tribe = Tribe.load("meeseeks")
    tribe.limits.max_rounds = 4
    box = Box(tribe, FunctionBrain(fn), workspace=tmp_path)
    result = box.summon("the real mission")
    assert box.meeseeks["M1"].goal == "the real mission"
    assert result.tribe.roles["boss"].summons is None  # unknown summons falls back to "more of me"
