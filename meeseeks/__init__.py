"""Mr. Meeseeks: summon goal-driven AI agent tribes that don't stop until the goal is done."""
from .box import Box, Event, Meeseek, Result
from .brain import AnthropicBrain, Brain, BrainError, FunctionBrain
from .demo import DemoBrain
from .local import OllamaBrain
from .tools import Toolbox
from .tribe import Limits, Pressure, Role, Tribe, TribeError, builtins

__all__ = [
    "Box", "Event", "Meeseek", "Result", "Brain", "BrainError", "AnthropicBrain", "FunctionBrain",
    "DemoBrain", "OllamaBrain", "Toolbox", "Tribe", "TribeError", "Role", "Pressure", "Limits", "builtins",
]
__version__ = "0.1.0"
