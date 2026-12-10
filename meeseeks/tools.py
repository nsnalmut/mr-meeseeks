"""Tools Meeseeks can use. Register your own with ``Toolbox.add``.

Built-in tools only touch files inside the workspace folder. A shell tool
exists but is off unless the *user* turns it on (``allow_shell=True`` /
``--allow-shell``); a tribe file can never turn it on.
"""
from __future__ import annotations

import asyncio
import inspect
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

MAX_READ = 20_000


@dataclass
class Tool:
    name: str
    description: str
    fn: Callable[..., Any]


class Toolbox:
    def __init__(self, workspace: str | Path, allow_shell: bool = False):
        self.workspace = Path(workspace).resolve()
        self.workspace.mkdir(parents=True, exist_ok=True)
        self.tools: dict[str, Tool] = {}
        self.add("write_file", "Write text to a file. args: {path, content}", self._write)
        self.add("read_file", "Read a text file. args: {path}", self._read)
        self.add("list_files", "List files in the workspace. args: {}", self._list)
        if allow_shell:
            self.add("shell", "Run a shell command in the workspace (60s limit). args: {command}", self._shell)

    def add(self, name: str, description: str, fn: Callable[..., Any]) -> None:
        self.tools[name] = Tool(name, description, fn)

    def describe(self) -> str:
        return "\n".join(f"- {t.name}: {t.description}" for t in self.tools.values())

    async def run(self, name: str, args: dict) -> str:
        tool = self.tools.get(name)
        if tool is None:
            return f"ERROR: no tool named {name!r}. Available: {', '.join(self.tools)}"
        try:
            out = tool.fn(**args)
            if inspect.isawaitable(out):
                out = await out
            return str(out)[:MAX_READ]
        except Exception as e:  # tool errors go back to the Meeseek, not up the stack
            return f"ERROR: {type(e).__name__}: {e}"

    # ---- built-ins -----------------------------------------------------
    def _safe(self, path: str) -> Path:
        p = (self.workspace / path).resolve()
        if p != self.workspace and self.workspace not in p.parents:
            raise PermissionError("path escapes the workspace")
        return p

    def _write(self, path: str, content: str) -> str:
        p = self._safe(path)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(content, encoding="utf-8")
        return f"wrote {len(content)} chars to {path}"

    def _read(self, path: str) -> str:
        return self._safe(path).read_text(encoding="utf-8")[:MAX_READ]

    def _list(self) -> str:
        files = [str(p.relative_to(self.workspace)) for p in self.workspace.rglob("*") if p.is_file()]
        return "\n".join(sorted(files)) or "(empty)"

    def snapshot(self, budget: int = 12_000) -> str:
        """File names plus the contents of small text files, for verifiers to actually check the work."""
        files = sorted(p for p in self.workspace.rglob("*") if p.is_file() and p.name != "meeseeks_run.jsonl")
        if not files:
            return "(empty)"
        parts = []
        for p in files:
            rel = p.relative_to(self.workspace)
            try:
                text = p.read_text(encoding="utf-8")
            except (UnicodeDecodeError, OSError):
                parts.append(f"--- {rel} (binary, {p.stat().st_size} bytes)")
                continue
            if budget <= 0:
                parts.append(f"--- {rel} ({len(text)} chars, not shown)")
                continue
            shown = text[:budget]
            budget -= len(shown)
            parts.append(f"--- {rel}\n{shown}" + ("\n[...truncated]" if len(shown) < len(text) else ""))
        return "\n".join(parts)

    async def _shell(self, command: str) -> str:
        proc = await asyncio.create_subprocess_shell(
            command, cwd=self.workspace,
            stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT,
        )
        try:
            out, _ = await asyncio.wait_for(proc.communicate(), timeout=60)
        except asyncio.TimeoutError:
            proc.kill()
            return "ERROR: timed out after 60s"
        return f"exit {proc.returncode}\n{out.decode(errors='replace')}"
