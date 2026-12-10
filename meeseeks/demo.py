"""A fake brain so you can watch a run without an API key or spending money.

It is deterministic: the root delegates, one worker gets stuck for a while
(so you see the button get pressed), then everyone finishes.
"""
from __future__ import annotations

import json
import re

from .brain import Brain


def _act(action: str, output: str = "", progress: int = 0, **kw) -> dict:
    base = {"thought": "", "action": action, "output": output, "progress": progress,
            "tool_name": "", "tool_args_json": "{}", "subgoals": [], "reassign": []}
    base.update(kw)
    return base


class DemoBrain(Brain):
    """``hopeless=True`` makes every Meeseek stall forever, so you can watch a frenzy."""

    def __init__(self, stubborn_rounds: int = 4, hopeless: bool = False):
        self.turns: dict[str, int] = {}
        self.stubborn_rounds = stubborn_rounds
        self.hopeless = hopeless

    async def think(self, *, system: str, prompt: str, schema: dict, effort: str) -> dict:
        props = schema["properties"]
        if "passed" in props:
            return {"passed": True, "feedback": "Looks complete."}
        me = re.search(r"Mr\. Meeseeks (M\d+)", system).group(1)
        if "attempt" in props:
            return {"attempt": f"{me}'s desperate attempt at the mission."}
        if "flaw" in props:
            rival = re.search(r"RIVAL (M\d+)", prompt).group(1)
            return {"flaw": f"{rival} just restated the goal.", "severity": 2 + int(rival[1:]) * 3 % 9}
        if "result" in props:
            return {"result": f"Merged by {me}: the best surviving parts, stitched together."}
        if "root_role" in props:
            return self._design_tribe(me, prompt, redesign="Redesign" in system)
        if self.hopeless:
            return _act("work", "staring into the void...", 5)
        goal = re.search(r"YOUR GOAL: (.*)", prompt).group(1)
        n = self.turns[me] = self.turns.get(me, 0) + 1
        is_root = "OVERALL MISSION" not in prompt
        is_helper = "summoned you because it is struggling" in prompt

        if is_root:
            if "Sub-goal done" not in prompt and "delegate:" in system and n == 1:
                return _act("delegate", "splitting the goal", 10, subgoals=[
                    {"goal": f"Research: {goal}", "role": "worker"},
                    {"goal": f"Draft: {goal}", "role": "worker"},
                    {"goal": f"Polish: {goal}", "role": "worker"},
                ])
            if "tool write_file" in prompt:  # it already saved the file (seen in its own action log)
                return _act("done", f"Finished: {goal}. See result.md.", 100)
            return _act("tool", "saving the result", 90, tool_name="write_file",
                        tool_args_json=json.dumps({"path": "result.md", "content": f"# {goal}\n\nAll parts done."}))

        if is_helper:
            return _act("done", f"Helper found a fresh angle on: {goal}", 100) if n >= 2 \
                else _act("work", "reading the blackboard for a different angle", 40)

        if "organised the tribe" in prompt:  # just got a new role: report in
            role = re.search(r"You are now a (\S+?)[ .]", prompt).group(1)
            return _act("work", f"reporting for duty as {role}", 60)

        # The "Draft" worker is stubborn: it stalls until its pain gets high enough.
        if goal.startswith("Draft") and n <= self.stubborn_rounds:
            return _act("work", "hmm, still thinking...", 20)
        if n == 1:
            return _act("work", f"started on: {goal}", 50)
        return _act("done", f"Completed: {goal}", 100)

    @staticmethod
    def _design_tribe(me: str, prompt: str, redesign: bool) -> dict:
        def role(name, text, summons, **kw):
            return {"name": name, "prompt": text, "can_delegate": False, "can_restructure": False,
                    "delegate_mode": "parallel", "summons": summons, "verify": False} | kw

        roles = [
            role("founder", "Split the mission, hand out the pieces, assemble the result.", "scout",
                 can_delegate=True, can_restructure=True),
            role("scout", "Find out what the mission needs before anyone builds.", "scout"),
            role("builder", "Build the actual deliverable from what the scouts found.", "critic"),
            role("critic", "Find what's wrong with a struggling builder's work and post the fix.", "critic",
                 verify=True),
        ]
        others = [i for i in re.findall(r"^\s+(M\d+) \[", prompt, re.M) if i != me]
        cycle = ["scout", "builder", "critic"]
        return {
            "thought": "One Meeseek stuck on drafting means we need scouts first and a critic on the builders.",
            "name": "war-room" if redesign else "assembly-line",
            "description": "Scouts find, builders build, critics fix, the founder assembles.",
            "culture": "Post what you found before you build on it.",
            "root_role": "founder",
            "roles": roles,
            "assignments": [{"id": i, "role": cycle[k % 3], "goal": ""} for k, i in enumerate(others)],
        }
