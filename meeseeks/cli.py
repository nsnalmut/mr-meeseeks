"""Command line: ``meeseeks summon "goal"``."""
from __future__ import annotations

import argparse
import json
import sys
from dataclasses import asdict
from pathlib import Path

from .box import Box, Event
from .tribe import Tribe, TribeError, builtins

ICONS = {
    "summon": "🟦", "act": "  ·", "tool": "  🔧", "press": "🔴", "poof": "💨", "verify": "🔍",
    "wake": "⏰", "restructure": "🔀", "error": "⚠️ ", "finish": "🏁",
    "frenzy": "🔥", "attack": "  ", "kill": "  ", "merge": "  ", "organize": "🏛️ ",
}


def _print(ev: Event) -> None:
    line = f"r{ev.round:<3} {ICONS.get(ev.kind, '  ')} {ev.who:>4}  {ev.text}"
    try:
        print(line, flush=True)
    except UnicodeEncodeError:  # old Windows consoles
        print(line.encode("ascii", "replace").decode(), flush=True)


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):  # emoji on old Windows consoles: degrade, don't crash
        try:
            stream.reconfigure(errors="replace")
        except (AttributeError, ValueError):
            pass
    p = argparse.ArgumentParser(prog="meeseeks", description="I'm Mr. Meeseeks, look at me!")
    sub = p.add_subparsers(dest="cmd", required=True)

    s = sub.add_parser("summon", help="press the box with a goal")
    s.add_argument("goal")
    s.add_argument("-t", "--tribe", default="meeseeks",
                   help="starting tribe (default: meeseeks, which designs its own structure): built-in name, path to a YAML file, https URL, or github:owner/repo/path.yaml[@branch]")
    s.add_argument("-w", "--workspace", default="meeseeks_workspace", help="folder the Meeseeks can read/write")
    s.add_argument("--brain", choices=["claude", "ollama", "demo", "demo-hopeless"], default="claude",
                   help="claude = Anthropic API; ollama = free local model; demo = offline fake, no AI at all; "
                        "demo-hopeless = a fake team that never succeeds")
    s.add_argument("--frenzy", action="store_true",
                   help="if the goal fails, the Meeseeks turn on each other and the best surviving work is returned")
    s.add_argument("--model", help="model name (default: claude-opus-5-5 for claude, qwen3:8b for ollama)")
    s.add_argument("--ollama-host", help="Ollama server URL (default: $OLLAMA_HOST or http://localhost:11434)")
    s.add_argument("--allow-shell", action="store_true", help="let Meeseeks run shell commands in the workspace")
    s.add_argument("--max-rounds", type=int, help="override the tribe's limit (0 = unlimited)")
    s.add_argument("--max-calls", type=int, help="override the tribe's limit (0 = unlimited)")
    s.add_argument("--max-population", type=int, help="override the tribe's limit (0 = unlimited)")
    s.add_argument("--max-minutes", type=float, help="wall-clock limit for the whole run (0 = unlimited)")
    s.add_argument("--organize-after", type=int, metavar="N",
                   help="the Meeseeks design their own tribe after N rounds (0 = never)")
    s.add_argument("--relentless", action="store_true",
                   help="no round limit: keep going until done (call limit still applies unless --max-calls 0)")

    sub.add_parser("tribes", help="list built-in tribes")
    sh = sub.add_parser("show", help="print a tribe's structure")
    sh.add_argument("tribe")

    a = p.parse_args(argv)
    try:
        if a.cmd == "tribes":
            for name in builtins():
                print(f"{name:<10} {Tribe.load(name).description}")
            return 0
        if a.cmd == "show":
            t = Tribe.load(a.tribe)
            print(f"{t.name}: {t.description}\nroot: {t.root}   effort: {t.base_effort}   verify: {t.verify}"
                  f"   on_failure: {t.on_failure}")
            for r in t.roles.values():
                flags = [f for f in ("can_delegate", "can_restructure", "verify") if getattr(r, f)]
                print(f"  {r.name:<12} summons -> {r.summons or r.name:<12} {' '.join(flags)} ({r.delegate_mode})")
            print(f"pressure: {t.pressure}\nlimits:   {t.limits}\norganize: {t.organize}")
            return 0

        tribe = Tribe.load(a.tribe)
    except TribeError as e:
        print(f"error: {e}", file=sys.stderr)
        return 2

    if a.relentless:
        tribe.limits.max_rounds = 0
    if a.frenzy:
        tribe.on_failure = "frenzy"
    if a.organize_after is not None:
        tribe.organize.after_rounds = a.organize_after
    for k in ("max_rounds", "max_calls", "max_population"):
        if getattr(a, k) is not None:
            setattr(tribe.limits, k, getattr(a, k))
    if a.max_minutes is not None:
        tribe.limits.max_seconds = a.max_minutes * 60

    if a.brain.startswith("demo"):
        from .demo import DemoBrain
        brain = DemoBrain(hopeless=a.brain == "demo-hopeless")
    elif a.brain == "ollama":
        from .local import DEFAULT_MODEL, OllamaBrain
        brain = OllamaBrain(model=a.model or DEFAULT_MODEL, host=a.ollama_host)
    else:
        from .brain import AnthropicBrain
        brain = AnthropicBrain(model=a.model or "claude-opus-5-5")

    log = Path(a.workspace) / "meeseeks_run.jsonl"
    log.parent.mkdir(parents=True, exist_ok=True)
    with open(log, "w", encoding="utf-8") as f:  # written live, so an interrupted run keeps its log
        def on_event(ev: Event) -> None:
            _print(ev)
            f.write(json.dumps(asdict(ev)) + "\n")
            f.flush()

        box = Box(tribe, brain, workspace=a.workspace, allow_shell=a.allow_shell, on_event=on_event)
        print(f"*presses the box* tribe={tribe.name} workspace={Path(a.workspace).resolve()}\n")
        try:
            result = box.summon(a.goal)
        except KeyboardInterrupt:
            print(f"\ninterrupted: everybody poofs. log: {log}")
            return 130
    mark = "✅" if result.success else ("🩸" if result.partial else "❌")
    print(f"\n{mark} {result.reason} | rounds={result.rounds} calls={result.calls} "
          f"summoned={result.total_summoned} peak={result.peak_population} | log: {log}")
    if result.tribe is not None and result.tribe.name != tribe.name:
        print(f"\n🏛️  The Meeseeks ended up organised as tribe '{result.tribe.name}'. "
              f"Saved to {Path(a.workspace) / 'tribe.yaml'} (reuse it with --tribe).")
    if result.output:
        print("\n" + result.output)
    return 0 if result.success else 1


if __name__ == "__main__":
    sys.exit(main())
