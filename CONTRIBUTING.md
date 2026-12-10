# Contributing

Thanks for wanting to help the Meeseeks finish their goals.

## Set up

```bash
git clone https://github.com/nsnalmut/mr-meeseeks
cd mr-meeseeks
pip install -e ".[dev]"
pytest
```

The tests need no network and no API key: they use the scripted `DemoBrain` and a fake Ollama server.

## Easiest contribution: a tribe

1. Add `meeseeks/tribes/<name>.yaml` (see the YAML reference in the README).
2. Run `pytest`. Every built-in tribe is automatically summoned with the demo brain and must finish.
3. Open a PR with a goal you tried it on and a few lines of the run.

Got a great `tribe.yaml` that your Meeseeks designed on their own? Share it with the "Share a tribe"
issue template.

## Code changes

- `meeseeks/box.py` is the engine: turns, pain, poofing, self-organisation, frenzy.
- `meeseeks/brain.py` holds the action schemas and the Claude brain; `meeseeks/local.py` the Ollama one.
- `meeseeks/tribe.py` loads and validates tribes.
- Keep the engine model-agnostic: anything model-specific belongs in a brain.
- Add a test for behaviour you change. `FunctionBrain` makes it easy to script exact model replies.
- If you change what a run looks like, regenerate the README animation: `python scripts/make_demo_svg.py`.

## Ground rules

- Tribes stay data-only: never add a tribe field that runs code or enables the shell.
- Meeseeks must never be able to raise their own limits or rewrite the root goal.
