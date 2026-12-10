"""Tribal structures: how a group of Meeseeks is organised.

A tribe is pure data (YAML or a dict). It never contains code, so loading a
tribe someone else published is safe in the sense that it can only change
prompts and rules, never run anything on your machine.
"""
from __future__ import annotations

import urllib.request
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

import yaml

BUILTIN_DIR = Path(__file__).parent / "tribes"

EFFORT_LADDER = ["low", "medium", "high", "xhigh", "max"]


class TribeError(ValueError):
    pass


@dataclass
class Role:
    name: str
    prompt: str
    can_delegate: bool = False
    can_restructure: bool = False
    delegate_mode: str = "parallel"  # parallel | sequential (pipeline)
    summons: str | None = None  # role summoned when this Meeseek presses the button
    verify: bool = False  # have its "done" claims checked before it poofs


@dataclass
class Pressure:
    """How fast existence becomes painful, and what pain does.

    pain = stalls / stall_limit + age / rounds_per_press + seconds / seconds_per_press
    Every time pain passes a whole number, the Meeseek presses the button and
    summons a helper. Any term set to 0 is switched off.
    """

    stall_limit: int = 3
    rounds_per_press: int = 6
    seconds_per_press: float = 0
    escalate_effort: bool = True


@dataclass
class Limits:
    """Safety rails. 0 means unlimited. Real agents cost real money."""

    max_population: int = 8
    max_depth: int = 3
    max_rounds: int = 40
    max_calls: int = 300
    max_seconds: float = 0


@dataclass
class Organize:
    """When the Meeseeks design their own tribe. 0 switches a setting off.

    after_rounds: the founder (root) designs the tribe once this many rounds have passed.
    every_rounds: if the goal still isn't done, they redesign it this often.
    Limits and pressure always stay as the user set them: Meeseeks can't raise their own budget.
    """

    after_rounds: int = 0
    every_rounds: int = 0
    max_roles: int = 6


@dataclass
class Tribe:
    name: str
    description: str
    root: str
    roles: dict[str, Role]
    pressure: Pressure = field(default_factory=Pressure)
    limits: Limits = field(default_factory=Limits)
    base_effort: str = "medium"
    verify: str = "self"  # none | self
    culture: str = ""  # extra instructions shared by every Meeseek in the tribe
    on_failure: str = "surrender"  # surrender | frenzy (they turn on each other, best work survives)
    organize: Organize = field(default_factory=Organize)  # Meeseeks redesign the tribe themselves

    # ---- loading -------------------------------------------------------
    @classmethod
    def load(cls, ref: str | Path | dict) -> "Tribe":
        """Load a tribe from a built-in name, a YAML path, an https URL, or a dict."""
        if isinstance(ref, dict):
            return cls.from_dict(ref)
        ref = str(ref)
        if ref.startswith("github:"):
            # github:owner/repo/path/to/tribe.yaml[@branch]
            spec = ref[len("github:"):]
            branch = "main"
            if "@" in spec:
                spec, branch = spec.rsplit("@", 1)
            owner, repo, path = spec.split("/", 2)
            ref = f"https://raw.githubusercontent.com/{owner}/{repo}/{branch}/{path}"
        if ref.startswith("https://"):
            with urllib.request.urlopen(ref, timeout=30) as resp:  # noqa: S310 - https only
                text = resp.read(1_000_000).decode("utf-8")
            return cls.from_dict(yaml.safe_load(text))
        if ref.startswith("http://"):
            raise TribeError("Refusing to load a tribe over plain http; use https.")
        path = Path(ref)
        if not path.is_file():  # a folder with the same name (e.g. ./meeseeks) is not a tribe
            builtin = BUILTIN_DIR / f"{ref}.yaml"
            if not builtin.exists():
                raise TribeError(f"No tribe called {ref!r}. Built-ins: {', '.join(builtins())}")
            path = builtin
        return cls.from_dict(yaml.safe_load(path.read_text(encoding="utf-8")))

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "Tribe":
        if not isinstance(data, dict):
            raise TribeError("A tribe must be a mapping.")
        raw_roles = data.get("roles") or {}
        if not raw_roles:
            raise TribeError("A tribe needs at least one role.")
        roles = {}
        for name, spec in raw_roles.items():
            spec = dict(spec or {})
            spec.pop("name", None)
            unknown = set(spec) - set(Role.__dataclass_fields__)
            if unknown:
                raise TribeError(f"Role {name!r} has unknown keys: {sorted(unknown)}")
            roles[name] = Role(name=name, prompt=spec.pop("prompt", ""), **spec)
        tribe = cls(
            name=data.get("name", "unnamed"),
            description=data.get("description", ""),
            root=data.get("root") or next(iter(roles)),
            roles=roles,
            pressure=Pressure(**(data.get("pressure") or {})),
            limits=Limits(**(data.get("limits") or {})),
            base_effort=data.get("base_effort", "medium"),
            verify=data.get("verify", "self"),
            culture=data.get("culture", ""),
            on_failure=data.get("on_failure", "surrender"),
            organize=Organize(**(data.get("organize") or {})),
        )
        tribe.validate()
        return tribe

    def validate(self) -> None:
        if self.root not in self.roles:
            raise TribeError(f"Root role {self.root!r} is not defined.")
        for role in self.roles.values():
            if role.summons and role.summons not in self.roles:
                raise TribeError(f"Role {role.name!r} summons unknown role {role.summons!r}.")
            if role.delegate_mode not in ("parallel", "sequential"):
                raise TribeError(f"Role {role.name!r}: delegate_mode must be parallel or sequential.")
        if self.base_effort not in EFFORT_LADDER:
            raise TribeError(f"base_effort must be one of {EFFORT_LADDER}.")
        if self.verify not in ("none", "self"):
            raise TribeError("verify must be 'none' or 'self'.")
        if self.on_failure not in ("surrender", "frenzy"):
            raise TribeError("on_failure must be 'surrender' or 'frenzy'.")


    def to_dict(self) -> dict[str, Any]:
        roles = {}
        for r in self.roles.values():
            d = {"prompt": r.prompt}
            for f in ("can_delegate", "can_restructure", "verify"):
                if getattr(r, f):
                    d[f] = True
            if r.delegate_mode != "parallel":
                d["delegate_mode"] = r.delegate_mode
            if r.summons:
                d["summons"] = r.summons
            roles[r.name] = d
        return {
            "name": self.name, "description": self.description, "root": self.root,
            "culture": self.culture, "base_effort": self.base_effort, "verify": self.verify,
            "on_failure": self.on_failure, "roles": roles,
            "pressure": asdict(self.pressure), "limits": asdict(self.limits), "organize": asdict(self.organize),
        }

    def to_yaml(self) -> str:
        return yaml.safe_dump(self.to_dict(), sort_keys=False, allow_unicode=True, width=100)


def builtins() -> list[str]:
    return sorted(p.stem for p in BUILTIN_DIR.glob("*.yaml"))
