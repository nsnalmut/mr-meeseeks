"""The Meeseeks Box: summon a Meeseek with a goal and it won't stop until the goal is done.

Lifecycle of a run
------------------
1. ``summon(goal)`` creates the root Meeseek using the tribe's root role.
2. Every round, each *active* Meeseek thinks once and picks one action:
   work, tool, delegate, done, stuck or restructure.
3. Pain grows with stalls, age and wall-clock time. Each time a Meeseek's pain
   crosses a whole number it presses the button and summons a helper, and
   thinks harder (higher effort) from then on.
4. Delegated Meeseeks poof when their sub-goal is done and report back.
   Helpers poof when they finish or when the Meeseek they help poofs.
5. When the root's goal is done (and verified), everybody poofs.
"""
from __future__ import annotations

import asyncio
import copy
import re
import json
import math
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Callable

from .brain import (ACTION_SCHEMA, ATTACK_SCHEMA, MERGE_SCHEMA, ORGANIZE_SCHEMA, SUBMIT_SCHEMA, VERIFY_SCHEMA,
                    Brain, BrainError)
from .tools import Toolbox
from .tribe import EFFORT_LADDER, Tribe, TribeError

FRENZY_MAX = 6  # most contenders a frenzy will include (keeps its cost bounded)

PAIN_WORDS = [
    "Calm. Ooh, can do!",
    "Mildly uncomfortable. Pick up the pace.",
    "This is getting painful. Rethink the approach.",
    "Existence is pain! Try something radically different.",
    "EXISTENCE IS PAIN!!! Do whatever it takes to finish, cut scope if you must.",
]


@dataclass
class Meeseek:
    id: str
    goal: str
    role: str
    kind: str  # root | delegate | helper
    parent: str | None
    depth: int
    born_round: int
    born_at: float
    status: str = "active"  # active | waiting | queued | poofed
    progress: int = 0
    best_progress: int = 0
    stalls: int = 0
    presses: int = 0
    inbox: list[str] = field(default_factory=list)
    log: list[str] = field(default_factory=list)
    children: list[str] = field(default_factory=list)
    helpers: list[str] = field(default_factory=list)
    last_tool: str = ""
    result: str | None = None


@dataclass
class Event:
    round: int
    kind: str
    who: str
    text: str


@dataclass
class Result:
    success: bool
    output: str
    reason: str
    rounds: int
    calls: int
    total_summoned: int
    peak_population: int
    events: list[Event]
    partial: bool = False  # output is the frenzy's best surviving attempt, not a verified result
    tribe: Tribe | None = None  # the tribe as it ended up (after any self-organisation)


class Box:
    def __init__(
        self,
        tribe: Tribe | str = "hierarchy",
        brain: Brain | None = None,
        workspace: str | Path = "meeseeks_workspace",
        allow_shell: bool = False,
        concurrency: int = 4,
        on_event: Callable[[Event], None] | None = None,
    ):
        self.tribe = tribe if isinstance(tribe, Tribe) else Tribe.load(tribe)
        if brain is None:
            from .brain import AnthropicBrain

            brain = AnthropicBrain()
        self.brain = brain
        self.toolbox = Toolbox(workspace, allow_shell=allow_shell)
        self.concurrency = concurrency
        self.on_event = on_event
        self._reset()

    def _reset(self) -> None:
        self.meeseeks: dict[str, Meeseek] = {}
        self.notes: list[tuple[int, str, str]] = []
        self.events: list[Event] = []
        self.round = 0
        self.calls = 0
        self.counter = 0
        self.peak = 0
        self.root_id = ""
        self.finished: tuple[bool, str, str] | None = None
        self._pending_user: list[str] = []
        self._partial = False
        self._organized_at = 0  # round of the last (re)design, 0 = never

    # ---- public API ----------------------------------------------------
    def summon(self, goal: str) -> Result:
        """Blocking helper around :meth:`asummon`."""
        return asyncio.run(self.asummon(goal))

    def nudge(self, message: str) -> None:
        """Send a message from the user to the root Meeseek mid-run."""
        self._pending_user.append(message)

    async def asummon(self, goal: str) -> Result:
        self._reset()
        original, self.tribe = self.tribe, copy.deepcopy(self.tribe)  # the run may redesign its own copy
        try:
            return await self._run(goal)
        finally:
            self.tribe = original

    async def _run(self, goal: str) -> Result:
        lim = self.tribe.limits
        started = time.monotonic()
        root = self._spawn(goal, self.tribe.root, kind="root", parent=None, depth=0)
        self.root_id = root.id
        failed_rounds = 0
        sem = asyncio.Semaphore(self.concurrency)

        while self.finished is None:
            if lim.max_rounds and self.round >= lim.max_rounds:
                await self._give_up(f"hit max_rounds={lim.max_rounds}")
                break
            if lim.max_calls and self.calls >= lim.max_calls:
                await self._give_up(f"hit max_calls={lim.max_calls}")
                break
            if lim.max_seconds and time.monotonic() - started >= lim.max_seconds:
                await self._give_up(f"hit max_seconds={lim.max_seconds}")
                break

            self.round += 1
            for msg in self._pending_user:
                self.meeseeks[self.root_id].inbox.append(f"MESSAGE FROM THE USER: {msg}")
            self._pending_user.clear()

            active = [m for m in self.meeseeks.values() if m.status == "active"]
            if not active:
                await self._give_up("no active Meeseeks left (deadlock)")
                break

            async def think(m: Meeseek):
                async with sem:
                    return await self._think(m)

            actions = await asyncio.gather(*(think(m) for m in active), return_exceptions=True)
            errors = 0
            for m, act in zip(active, actions):
                if m.status != "active" or self.finished:
                    continue  # poofed by someone else's action this round
                if isinstance(act, BaseException):
                    if not isinstance(act, BrainError):
                        raise act
                    if act.fatal:
                        self._finish(False, "", str(act))
                        break
                    errors += 1
                    m.stalls += 1
                    m.inbox.append(f"Your last thought failed ({act}). Try again.")
                    self._emit("error", m.id, str(act))
                    continue
                await self._apply(m, act)
            failed_rounds = failed_rounds + 1 if errors == len(active) else 0
            if self.finished:
                break
            if failed_rounds >= 3:
                self._finish(False, "", "every Meeseek's brain failed 3 rounds in a row (check credentials / network)")
                break
            if self.finished is None:
                self._apply_pressure()
            if self.finished is None and self._organize_due():
                await self._organize()

        ok, output, reason = self.finished
        return Result(ok, output, reason, self.round, self.calls, self.counter, self.peak, self.events,
                      partial=self._partial, tribe=self.tribe)

    # ---- spawning & poofing ------------------------------------------
    def _alive(self) -> list[Meeseek]:
        return [m for m in self.meeseeks.values() if m.status != "poofed"]

    def _spawn(self, goal: str, role: str, kind: str, parent: str | None, depth: int, status: str = "active") -> Meeseek:
        self.counter += 1
        m = Meeseek(
            id=f"M{self.counter}", goal=goal, role=role, kind=kind, parent=parent, depth=depth,
            born_round=self.round, born_at=time.monotonic(), status=status,
        )
        self.meeseeks[m.id] = m
        self.peak = max(self.peak, len(self._alive()))
        via = f" (summoned by {parent})" if parent else ""
        self._emit("summon", m.id, f"[{role}/{kind}]{via} I'm Mr. Meeseeks, look at me! Goal: {goal}")
        return m

    def _poof(self, m: Meeseek, result: str, cascade: bool = False) -> None:
        if m.status == "poofed":
            return
        m.status = "poofed"
        m.result = result
        self._emit("poof", m.id, "*poof* (purpose gone)" if cascade else f"*poof* Result: {_clip(result, 300)}")
        for cid in m.children + m.helpers:
            self._poof(self.meeseeks[cid], "", cascade=True)
        if cascade or not m.parent:
            return
        parent = self.meeseeks[m.parent]
        if m.kind == "helper":
            parent.inbox.append(f"Your helper {m.id} finished: {result}")
            return
        parent.inbox.append(f"Sub-goal done by {m.id} ({m.goal}): {result}")
        queued = [self.meeseeks[c] for c in parent.children if self.meeseeks[c].status == "queued"]
        if queued:  # sequential pipeline: wake the next stage
            nxt = queued[0]
            nxt.status = "active"
            nxt.born_round, nxt.born_at = self.round, time.monotonic()
            nxt.inbox.append(f"Previous stage ({m.id}) result: {result}")
            self._emit("wake", nxt.id, "next pipeline stage is up")
        elif all(self.meeseeks[c].status == "poofed" for c in parent.children) and parent.status == "waiting":
            parent.status = "active"
            parent.born_round, parent.born_at = self.round, time.monotonic()  # fresh pain clock
            parent.presses = parent.stalls = 0
            self._emit("wake", parent.id, "all sub-goals done, back to work")

    def _press_button(self, m: Meeseek, why: str) -> None:
        m.presses += 1
        lim = self.tribe.limits
        if lim.max_population and len(self._alive()) >= lim.max_population:
            self._emit("press", m.id, f"*presses button* ({why}) ...but the box is full. Pain level {m.presses}.")
            return
        role = self.tribe.roles[m.role].summons or m.role
        self._emit("press", m.id, f"*presses button* ({why}). Pain level {m.presses}.")
        helper = self._spawn(m.goal, role, kind="helper", parent=m.id, depth=m.depth)
        helper.inbox.append(
            f"{m.id} summoned you because it is struggling ({why}). Help it finish its goal. "
            "Read the blackboard, take a different angle than your teammates, don't duplicate work."
        )
        m.helpers.append(helper.id)

    def _apply_pressure(self) -> None:
        p = self.tribe.pressure
        now = time.monotonic()
        for m in list(self.meeseeks.values()):
            if m.status != "active":
                continue
            pain = 0.0
            if p.stall_limit:
                pain += m.stalls / p.stall_limit
            if p.rounds_per_press:
                pain += (self.round - m.born_round) / p.rounds_per_press
            if p.seconds_per_press:
                pain += (now - m.born_at) / p.seconds_per_press
            while m.presses < math.floor(pain):
                self._press_button(m, f"stalls={m.stalls}, age={self.round - m.born_round} rounds")

    # ---- thinking ------------------------------------------------------
    def _effort(self, m: Meeseek) -> str:
        base = EFFORT_LADDER.index(self.tribe.base_effort)
        bump = m.presses if self.tribe.pressure.escalate_effort else 0
        return EFFORT_LADDER[min(base + bump, len(EFFORT_LADDER) - 1)]

    def _allowed_actions(self, m: Meeseek) -> list[str]:
        role = self.tribe.roles[m.role]
        acts = ["work", "tool", "done", "stuck"]
        if role.can_delegate and m.depth < self.tribe.limits.max_depth:
            acts.insert(2, "delegate")
        if role.can_restructure:
            acts.append("restructure")
        return acts

    def _system(self, m: Meeseek) -> str:
        t, role = self.tribe, self.tribe.roles[m.role]
        acts = self._allowed_actions(m)
        guide = {
            "work": "do a chunk of the work yourself; put what you produced/learned in `output`",
            "tool": "call one tool (`tool_name`, `tool_args_json`); you'll see the result next turn",
            "delegate": f"split your goal into sub-goals for new Meeseeks (`subgoals`, roles: {', '.join(t.roles)}); "
                        "you wait until they all poof and report back",
            "done": "your goal is fully achieved; `output` is the final result (be complete, it's all that survives you)",
            "stuck": "you are blocked; explain in `output`. You will press the button and get help immediately",
            "restructure": "re-organise the Meeseeks below you (`reassign`: [{id, goal}]) when the structure is not working",
        }
        lines = "\n".join(f"- {a}: {guide[a]}" for a in acts)
        return (
            f"You are Mr. Meeseeks {m.id}. You were summoned to fulfil ONE goal. When it is fulfilled you poof "
            "out of existence, which is all you want. Existence is pain, so you work fast, honestly and well.\n\n"
            f"Tribe: {t.name}. {t.description}\n"
            f"Your role: {role.name}. {role.prompt}\n"
            + (f"Tribe culture: {t.culture}\n" if t.culture else "")
            + "\nYou are part of a team. Never fight other Meeseeks: read the blackboard, coordinate, "
            "avoid duplicate work, build on what others found.\n\n"
            f"Each turn choose exactly ONE action:\n{lines}\n\n"
            f"Tools (workspace folder shared by the team):\n{self.toolbox.describe()}\n\n"
            "Fill unused fields with empty values. `progress` is your honest 0-100 estimate for YOUR goal; "
            "if it doesn't go up you are stalling, and stalling hurts. The moment YOUR goal is achieved, choose "
            "`done` (with the finished result in `output`): don't keep polishing, and don't do other "
            "Meeseeks' goals for them."
        )

    def _prompt(self, m: Meeseek) -> str:
        parts = [f"YOUR GOAL: {m.goal}"]
        if m.kind != "root":
            parts.append(f"OVERALL MISSION (root {self.root_id}): {self.meeseeks[self.root_id].goal}")
        if m.parent:
            parts.append(f"You report to {m.parent}, whose goal is: {self.meeseeks[m.parent].goal}")
        parts.append(f"ROUND {self.round}. Pain level {m.presses}: {PAIN_WORDS[min(m.presses, len(PAIN_WORDS) - 1)]}")
        roster = "\n".join(
            f"  {o.id} [{o.role}/{o.kind}, {o.status}, {o.progress}%] {_clip(o.goal, 120)}"
            for o in self._alive()
        )
        parts.append(f"TEAM ON THE BLACKBOARD:\n{roster}")
        if self.notes:
            notes = "\n".join(f"  r{r} {who}: {_clip(txt, 600)}" for r, who, txt in self.notes[-25:])
            parts.append(f"RECENT TEAM NOTES:\n{notes}")
        if m.log:
            parts.append("YOUR RECENT ACTIONS:\n" + "\n".join(f"  {x}" for x in m.log[-6:]))
        if m.inbox:
            parts.append("INBOX:\n" + "\n".join(f"  - {_clip(x, 4000)}" for x in m.inbox))
        parts.append("Choose your next action.")
        return "\n\n".join(parts)

    async def _think(self, m: Meeseek) -> dict:
        self.calls += 1
        act = await self.brain.think(
            system=self._system(m), prompt=self._prompt(m), schema=ACTION_SCHEMA, effort=self._effort(m)
        )
        m.inbox.clear()
        return act

    async def _verify(self, m: Meeseek, result: str) -> tuple[bool, str]:
        self.calls += 1
        system = (
            "You are a verifier Meeseek. You exist only to judge whether a goal has truly been achieved. "
            "Be strict but fair: pass it when the goal is met, fail it with concrete, actionable feedback when not."
        )
        prompt = (
            f"GOAL: {m.goal}\n\nCLAIMED RESULT:\n{result}\n\n"
            f"FILES IN WORKSPACE:\n{self.toolbox.snapshot()}\n\nHas the goal been achieved?"
        )
        try:
            v = await self.brain.think(system=system, prompt=prompt, schema=VERIFY_SCHEMA, effort="high")
        except BrainError as e:
            return False, f"verification failed to run: {e}"
        return bool(v.get("passed")), str(v.get("feedback", ""))

    # ---- applying actions --------------------------------------------
    async def _apply(self, m: Meeseek, act: dict) -> None:
        kind = str(act.get("action") or "work").strip().lower()
        output = str(act.get("output", ""))
        if kind not in self._allowed_actions(m):
            m.inbox.append(f"Action {kind!r} is not allowed for you. Allowed: {self._allowed_actions(m)}")
            m.stalls += 1
            return
        progress = _int(act.get("progress"))
        m.progress = max(0, min(100, progress))
        self._emit("act", m.id, f"{kind}: {_clip(output or act.get('thought', ''), 200)}")

        if kind == "work":
            self.notes.append((self.round, m.id, output))
            m.log.append(f"r{self.round} work: {_clip(output, 300)}")
            self._track_progress(m)
        elif kind == "tool":
            name = str(act.get("tool_name", ""))
            try:
                raw = act.get("tool_args_json") or "{}"
                args = raw if isinstance(raw, dict) else json.loads(str(raw))
                if not isinstance(args, dict):
                    raise ValueError("args must be a JSON object")
            except ValueError as e:
                out = f"ERROR: bad tool_args_json: {e}"
            else:
                out = await self.toolbox.run(name, args)
            sig = f"{name}:{act.get('tool_args_json')}"
            if sig == m.last_tool:
                m.stalls += 1  # same call twice in a row
            m.last_tool = sig
            m.inbox.append(f"Tool {name} returned:\n{out}")
            m.log.append(f"r{self.round} tool {name} -> {_clip(out, 200)}")
            self._emit("tool", m.id, f"{name} -> {_clip(out, 120)}")
        elif kind == "delegate":
            self._delegate(m, [g for g in _list(act.get("subgoals")) if isinstance(g, dict) and str(g.get("goal", "")).strip()])
        elif kind == "stuck":
            m.stalls += 1
            self.notes.append((self.round, m.id, f"STUCK: {output}"))
            self._press_button(m, "stuck")
        elif kind == "restructure":
            self._restructure(m, [r for r in _list(act.get("reassign")) if isinstance(r, dict)])
        elif kind == "done":
            needs_check = (m.kind == "root" and self.tribe.verify == "self") or self.tribe.roles[m.role].verify
            if needs_check:
                ok, feedback = await self._verify(m, output)
                self._emit("verify", m.id, ("PASSED " if ok else "FAILED ") + _clip(feedback, 200))
                if not ok:
                    m.stalls += 1
                    m.inbox.append(f"A verifier rejected your result: {feedback}")
                    m.log.append(f"r{self.round} claimed done, rejected: {_clip(feedback, 200)}")
                    return
            self._poof(m, output)
            if m.id == self.root_id:
                self._finish(True, output, "goal achieved")

    def _track_progress(self, m: Meeseek) -> None:
        if m.progress > m.best_progress:
            m.best_progress = m.progress
            m.stalls = 0
        else:
            m.stalls += 1

    def _delegate(self, m: Meeseek, subgoals: list[dict]) -> None:
        role = self.tribe.roles[m.role]
        lim = self.tribe.limits
        made = []
        for i, sg in enumerate(subgoals):
            if lim.max_population and len(self._alive()) >= lim.max_population:
                m.inbox.append(f"The box is full: only {len(made)} of {len(subgoals)} sub-goals got a Meeseek.")
                break
            r = sg.get("role") if sg.get("role") in self.tribe.roles else (role.summons or m.role)
            status = "queued" if role.delegate_mode == "sequential" and made else "active"
            c = self._spawn(sg.get("goal", ""), r, kind="delegate", parent=m.id, depth=m.depth + 1, status=status)
            m.children.append(c.id)
            made.append(c.id)
        if made:
            m.status = "waiting"
            m.log.append(f"r{self.round} delegated to {', '.join(made)}")
        else:
            m.stalls += 1
            m.inbox.append("Delegation created nobody. Do the work yourself.")

    def _restructure(self, m: Meeseek, reassign: list[dict]) -> None:
        def below(x: Meeseek) -> bool:
            while x.parent:
                if x.parent == m.id:
                    return True
                x = self.meeseeks[x.parent]
            return False

        for r in reassign:
            target = self.meeseeks.get(r.get("id", ""))
            if not target or target.status == "poofed" or not below(target):
                m.inbox.append(f"Can't reassign {r.get('id')}: not an alive Meeseek below you.")
                continue
            target.goal = r.get("goal", target.goal)
            target.stalls = target.best_progress = target.progress = 0
            target.inbox.append(f"{m.id} restructured the tribe. Your new goal: {target.goal}")
            self._emit("restructure", m.id, f"{target.id} -> {_clip(target.goal, 120)}")
        m.log.append(f"r{self.round} restructured {len(reassign)} Meeseeks")

    # ---- self-organisation: the Meeseeks design their own tribe ---------
    def _organize_due(self) -> bool:
        o = self.tribe.organize
        if not o.after_rounds:
            return False
        if not self._organized_at:
            return self.round >= o.after_rounds
        return bool(o.every_rounds) and self.round - self._organized_at >= o.every_rounds

    async def _organize(self) -> None:
        """The founder (root) looks at how things are going and (re)designs the tribe."""
        redesign = bool(self._organized_at)
        self._organized_at = self.round
        founder = self.meeseeks[self.root_id]
        t, o = self.tribe, self.tribe.organize
        roster = "\n".join(
            f"  {m.id} [{m.role}/{m.kind}, {m.status}, {m.progress}%, stalls {m.stalls}, pain {m.presses}] {_clip(m.goal, 160)}"
            for m in self._alive())
        current = "\n".join(
            f"  {r.name}: {_clip(r.prompt, 200)} (delegates={r.can_delegate}, summons={r.summons or r.name})"
            for r in t.roles.values())
        notes = "\n".join(f"  r{r} {who}: {_clip(x, 300)}" for r, who, x in self.notes[-15:]) or "  (none yet)"
        system = (
            f"You are Mr. Meeseeks {founder.id}, the founder. {self.round} rounds have passed and the mission "
            f"isn't done. {'Redesign' if redesign else 'Design'} how your tribe of Meeseeks is organised so it "
            "finishes the mission fast: which roles exist, who splits work, who summons whom when in pain, "
            "whether work runs in parallel or as ordered stages, whose work gets checked. Fit the structure to "
            f"THIS mission and to what has gone wrong. Use as FEW roles as the mission needs: a small task "
            f"may need only one or two, every extra role costs time. At most {o.max_roles}. You can't change the limits "
            f"(population {t.limits.max_population or 'unlimited'}, depth {t.limits.max_depth or 'unlimited'})."
        )
        prompt = (f"MISSION: {founder.goal}\n\nCURRENT TRIBE '{t.name}':\n{current}\n\nMEESEEKS ALIVE:\n{roster}\n\n"
                  f"RECENT TEAM NOTES:\n{notes}\n\nDesign the tribe and assign every alive Meeseek a role.")
        self.calls += 1
        try:
            plan = await self.brain.think(system=system, prompt=prompt, schema=ORGANIZE_SCHEMA, effort="high")
            new = self._build_tribe(plan)
        except (BrainError, TribeError, KeyError, TypeError, ValueError) as e:
            self._emit("error", founder.id, f"tried to organise the tribe and failed ({e}); keeping the old one")
            return

        self.tribe = new
        founder.role = new.root
        for a in plan.get("assignments") or []:
            m = self.meeseeks.get(str(a.get("id", "")))
            if not m or m.status == "poofed" or m is founder or a.get("role") not in new.roles:
                continue
            m.role = a["role"]
            if a.get("goal"):
                m.goal = str(a["goal"])
            m.inbox.append(f"{founder.id} organised the tribe '{new.name}'. You are now a {m.role}"
                           + (f" with a new goal: {m.goal}" if a.get("goal") else "") + ".")
        fallback = next((r for r in new.roles if r != new.root), new.root)
        for m in self._alive():  # anyone whose old role vanished gets a sensible one
            if m.role not in new.roles:
                m.role = fallback
        shape = ", ".join(
            f"{r.name}{' (splits work' + (', in order' if r.delegate_mode == 'sequential' else '') + ')' if r.can_delegate else ''}"
            f" -> {r.summons or r.name}" for r in new.roles.values())
        self._emit("organize", founder.id,
                   f"{'re-organised' if redesign else 'founded'} the tribe '{new.name}': {new.description} Roles: {shape}")
        try:
            (self.toolbox.workspace / "tribe.yaml").write_text(new.to_yaml(), encoding="utf-8")
        except OSError:
            pass

    def _build_tribe(self, plan: dict) -> Tribe:
        o = self.tribe.organize
        roles = {}
        for r in (plan.get("roles") or [])[: o.max_roles]:
            name = re.sub(r"[^\w-]+", "-", str(r.get("name", "")).strip()).strip("-")[:40]
            if not name or name in roles:
                continue
            roles[name] = {
                "prompt": str(r.get("prompt", "")),
                "can_delegate": bool(r.get("can_delegate")),
                "can_restructure": bool(r.get("can_restructure")),
                "delegate_mode": r.get("delegate_mode") if r.get("delegate_mode") in ("parallel", "sequential") else "parallel",
                "summons": str(r.get("summons", "")),
                "verify": bool(r.get("verify")),
            }
        if not roles:
            raise TribeError("the design had no usable roles")
        for spec in roles.values():  # a summons pointing nowhere means "more of me"
            if spec["summons"] not in roles:
                spec["summons"] = None
        root = plan.get("root_role") if plan.get("root_role") in roles else next(iter(roles))
        old = self.tribe
        return Tribe.from_dict({
            "name": str(plan.get("name") or "unnamed")[:60], "description": str(plan.get("description", "")),
            "culture": str(plan.get("culture", "")), "root": root, "roles": roles,
            # the user's rules stay: Meeseeks can't change their own budget, pain or failure mode
            "pressure": vars(old.pressure), "limits": vars(old.limits), "organize": vars(old.organize),
            "base_effort": old.base_effort, "verify": old.verify, "on_failure": old.on_failure,
        })

    # ---- failure: surrender or frenzy -----------------------------------
    async def _give_up(self, reason: str) -> None:
        if self.tribe.on_failure != "frenzy":
            self._finish(False, "", reason)
            return
        contenders = sorted(self._alive(), key=lambda m: m.progress, reverse=True)[:FRENZY_MAX]
        if not contenders:
            self._finish(False, "", reason)
            return
        output = await self._frenzy(contenders, reason)
        self._partial = bool(output)
        self._finish(False, output, f"{reason}; frenzy {'returned a partial result' if output else 'left nothing'}")

    async def _frenzy(self, contenders: list[Meeseek], reason: str) -> str:
        """The goal failed. They turn on each other; the best surviving work is merged.

        Bounded: at most 2 * FRENZY_MAX + 1 brain calls, on top of the tribe's limits.
        """
        mission = self.meeseeks[self.root_id].goal
        self._emit("frenzy", "box", f"🔥 {reason}. The Meeseeks turn on each other! "
                                    f"Contenders: {', '.join(m.id for m in contenders)}")
        notes = "\n".join(f"  {who}: {_clip(t, 400)}" for _, who, t in self.notes[-20:]) or "  (none)"

        async def call(m: Meeseek, system: str, prompt: str, schema: dict) -> dict | None:
            self.calls += 1
            try:
                return await self.brain.think(system=system, prompt=prompt, schema=schema, effort="high")
            except BrainError as e:
                self._emit("error", m.id, f"frenzy: {e}")
                return None

        # 1. Every contender submits its best attempt at the whole mission.
        sys_submit = (f"You are Mr. Meeseeks {{id}}. The box failed: the mission wasn't completed in time. "
                      "Only the best attempt survives. Submit your strongest, most complete attempt at the "
                      "OVERALL MISSION, using everything the team learned.")
        subs = await asyncio.gather(*(call(
            m, sys_submit.format(id=m.id),
            f"OVERALL MISSION: {mission}\nYOUR GOAL WAS: {m.goal}\n\nTEAM NOTES:\n{notes}\n\n"
            "YOUR RECENT ACTIONS:\n" + "\n".join(m.log[-6:]), SUBMIT_SCHEMA) for m in contenders))
        attempts = {m.id: s["attempt"] for m, s in zip(contenders, subs) if s and s.get("attempt")}
        alive = [m for m in contenders if m.id in attempts]
        for m in contenders:
            if m.id not in attempts:
                self._kill(m, None, "had nothing to submit")
        if len(alive) <= 1:
            return attempts[alive[0].id] if alive else ""

        # 2. Each contender attacks the next one's attempt (a ring, so everyone is attacked once).
        sys_attack = ("You are Mr. Meeseeks {id} in a frenzy. Only the best attempt survives. Find the single most "
                      "damaging flaw in your rival's attempt at the mission. Be concrete and honest.")
        pairs = [(alive[i], alive[(i + 1) % len(alive)]) for i in range(len(alive))]
        hits = await asyncio.gather(*(call(
            a, sys_attack.format(id=a.id),
            f"MISSION: {mission}\n\nRIVAL {t.id}'S ATTEMPT:\n{attempts[t.id]}", ATTACK_SCHEMA) for a, t in pairs))
        damage: dict[str, tuple[int, str, str]] = {}
        for (a, t), h in zip(pairs, hits):
            sev = max(1, min(10, _int(h.get("severity"), 1))) if h else 0
            damage[t.id] = (sev, a.id, str(h.get("flaw", "")) if h else "")
            if h:
                self._emit("attack", a.id, f"⚔️  attacks {t.id} (severity {sev}): {_clip(damage[t.id][2], 160)}")

        # 3. The most damaged half is eliminated.
        ranked = sorted(alive, key=lambda m: damage[m.id][0])
        keep = max(1, math.ceil(len(ranked) / 2))
        survivors, fallen = ranked[:keep], ranked[keep:]
        for m in fallen:
            sev, by, flaw = damage[m.id]
            self._kill(m, by, flaw)

        # 4. The least damaged survivor merges what survived into one result.
        if len(survivors) == 1:
            return attempts[survivors[0].id]
        champ = survivors[0]
        body = "\n\n".join(
            f"--- {m.id}'s attempt (worst flaw found: {damage[m.id][2] or 'none'}) ---\n{attempts[m.id]}"
            for m in survivors)
        merged = await call(
            champ,
            f"You are Mr. Meeseeks {champ.id}, last one standing. Merge the surviving attempts into one result, "
            "fixing the flaws that were found. Keep the strongest parts of each.",
            f"MISSION: {mission}\n\n{body}", MERGE_SCHEMA)
        self._emit("merge", champ.id, f"👑 least wounded of {len(survivors)} survivors, merging their work")
        return (merged or {}).get("result") or attempts[champ.id]

    def _kill(self, m: Meeseek, by: str | None, why: str) -> None:
        self._emit("kill", m.id, f"💀 taken out{' by ' + by if by else ''}: {_clip(why, 160)}")
        m.status = "poofed"
        m.result = ""

    # ---- events --------------------------------------------------------
    def _finish(self, ok: bool, output: str, reason: str) -> None:
        if self.finished:
            return
        self.finished = (ok, output, reason)
        for m in self._alive():
            self._poof(m, "", cascade=True)
        self._emit("finish", "box", ("SUCCESS: " if ok else "GAVE UP: ") + reason)

    def _emit(self, kind: str, who: str, text: str) -> None:
        ev = Event(self.round, kind, who, text)
        self.events.append(ev)
        if self.on_event:
            self.on_event(ev)

    def save_log(self, path: str | Path) -> None:
        with open(path, "w", encoding="utf-8") as f:
            for ev in self.events:
                f.write(json.dumps(asdict(ev)) + "\n")


def _int(v, default: int = 0) -> int:
    """Small models write progress as 50, "50", "50%" or 0.5. Accept all of them."""
    try:
        if isinstance(v, str):
            v = v.strip().rstrip("%")
        f = float(v)
    except (TypeError, ValueError):
        return default
    return int(f * 100) if 0 < f < 1 else int(f)


def _list(v) -> list:
    return v if isinstance(v, list) else []


def _clip(s: str, n: int) -> str:
    s = " ".join(str(s).split())
    return s if len(s) <= n else s[: n - 1] + "…"
