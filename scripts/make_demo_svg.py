"""Render assets/demo.svg: an animated terminal recording of a real (offline) Meeseeks run.

    python scripts/make_demo_svg.py

Uses the scripted DemoBrain, so it is free and the same every time. GitHub plays
the CSS animation inside the SVG, looping.
"""
from __future__ import annotations

import re
import sys
import tempfile
from html import escape
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from meeseeks import Box, DemoBrain, Tribe  # noqa: E402

GOAL = "Solve world hunger"
KEEP = {"summon", "press", "organize", "frenzy", "attack", "kill", "merge", "finish"}
ICON = {"summon": "🟦", "press": "🔴", "organize": "🏛 ", "frenzy": "🔥", "attack": "⚔ ",
        "kill": "💀", "merge": "👑", "finish": "🩸"}
COLOR = {"summon": "#79c0ff", "press": "#ff7b72", "organize": "#d2a8ff", "frenzy": "#ffa657",
         "attack": "#ff7b72", "kill": "#ff7b72", "merge": "#f2cc60", "finish": "#f2cc60"}
WIDTH, LINE_H, PAD, MAXC = 900, 22, 18, 92


def lines() -> list[tuple[str, str]]:
    tribe = Tribe.load("meeseeks")
    tribe.limits.max_rounds = 14
    tribe.limits.max_population = 6
    with tempfile.TemporaryDirectory() as ws:
        result = Box(tribe, DemoBrain(hopeless=True), workspace=ws).summon(GOAL)
    out, presses = [], 0
    for e in result.events:
        if e.kind not in KEEP:
            continue
        text = e.text
        if e.kind == "summon":
            text = text.split(" Goal:")[0]
        if e.kind == "press":
            presses += 1
            if presses > 4 or "full" in text:
                continue
        if e.kind == "organize":
            roles = re.findall(r"(?:^|, )([\w-]+)(?= \(| ->)", text.split("Roles: ")[-1])
            text = text.split(":")[0] + " → roles: " + ", ".join(roles)
        if e.kind == "finish":
            text = "frenzy returned the best surviving work (partial result)"
        if e.kind in ("attack", "kill", "merge", "frenzy"):
            text = text.replace("🔥 ", "").replace("⚔️  ", "").replace("💀 ", "").replace("👑 ", "")
            text = text.split(" Contenders")[0].split(":")[0]
        line = f"r{e.round:<3} {ICON[e.kind]} {e.who:>3}  {text}"
        out.append((e.kind, line if len(line) <= MAXC else line[: MAXC - 1] + "…"))
    return out


def render(rows: list[tuple[str, str]]) -> str:
    prompt = f'$ meeseeks summon "{GOAL}" --brain demo-hopeless'
    all_rows = [("cmd", prompt), ("blank", "")] + rows
    step, hold = 0.45, 6.0
    total = len(all_rows) * step + hold
    height = PAD * 2 + 34 + LINE_H * len(all_rows)
    css, body = [], []
    for i, (kind, text) in enumerate(all_rows):
        on = i * step / total * 100
        css.append(f"@keyframes a{i}{{0%,{on:.2f}%{{opacity:0}}{on + 0.5:.2f}%,96%{{opacity:1}}100%{{opacity:0}}}}"
                   f".l{i}{{animation:a{i} {total:.1f}s linear infinite}}")
        y = PAD + 34 + LINE_H * (i + 1)
        color = "#e6edf3" if kind == "cmd" else COLOR.get(kind, "#8b949e")
        body.append(f'<text class="l{i}" x="{PAD}" y="{y}" fill="{color}">{escape(text)}</text>')
    dots = "".join(f'<circle cx="{PAD + 8 + k * 20}" cy="{PAD + 6}" r="6" fill="{c}"/>'
                   for k, c in enumerate(["#ff5f56", "#ffbd2e", "#27c93f"]))
    return f"""<svg xmlns="http://www.w3.org/2000/svg" width="{WIDTH}" height="{height}" viewBox="0 0 {WIDTH} {height}" role="img" aria-label="Animated terminal: Meeseeks are summoned, press the button, organise a tribe, then turn on each other in a frenzy">
<style>text{{font:14px ui-monospace,SFMono-Regular,Menlo,Consolas,monospace;white-space:pre;opacity:0}}{''.join(css)}@media (prefers-reduced-motion:reduce){{text{{animation:none!important;opacity:1}}}}</style>
<rect width="{WIDTH}" height="{height}" rx="10" fill="#0d1117"/>
{dots}
<text x="{WIDTH / 2}" y="{PAD + 11}" fill="#8b949e" text-anchor="middle" style="opacity:1">meeseeks</text>
{chr(10).join(body)}
</svg>
"""


if __name__ == "__main__":
    target = ROOT / "assets" / "demo.svg"
    target.parent.mkdir(exist_ok=True)
    rows = lines()
    target.write_text(render(rows), encoding="utf-8")
    print(f"wrote {target} ({len(rows)} lines)")
