<div align="center">

# Mr. Meeseeks

### Press the box. State a goal. They don't stop until it's done.

**AI agents that summon more of themselves when they struggle, design their own team structure,
and poof when the job is finished.** If they fail, they turn on each other and hand you whatever survives.

[![tests](https://github.com/nsnalmut/mr-meeseeks/actions/workflows/tests.yml/badge.svg)](https://github.com/nsnalmut/mr-meeseeks/actions/workflows/tests.yml)
![python](https://img.shields.io/badge/python-3.10%2B-blue)
![license](https://img.shields.io/badge/license-MIT-green)
![status](https://img.shields.io/badge/status-alpha-orange)

<img src="assets/demo.svg" alt="Meeseeks being summoned, pressing the button for help, founding a tribe, then turning on each other in a frenzy" width="820">

</div>

---

## Try it in 30 seconds (no API key, no money)

```bash
pip install git+https://github.com/nsnalmut/mr-meeseeks
meeseeks summon "Solve world hunger" --brain demo-hopeless
```

That's the run in the animation above: a scripted fake brain, so it costs nothing. Now give them a real one.

**Free, on your own machine** with [Ollama](https://ollama.com):

```bash
ollama pull qwen3:8b
meeseeks summon "Write a haiku about bees and save it to haiku.md" --brain ollama
```

**With Claude** (`pip install "mr-meeseeks[anthropic] @ git+https://github.com/nsnalmut/mr-meeseeks"`):

```bash
ant auth login        # or set ANTHROPIC_API_KEY
meeseeks summon "Research 3 static site generators and write a comparison to report.md"
```

---

## Why this exists

Most agent frameworks make **you** draw the org chart before anything runs: this agent hands off to
that agent, three researchers, one writer, a fixed loop. Then the task turns out harder (or easier) than
you guessed, and the chart is wrong.

Meeseeks flip that around:

| | Typical agent framework | Mr. Meeseeks |
|---|---|---|
| Team size | Fixed up front | **Grows under pressure**: stuck agents summon help |
| Structure | You design it | **The agents design it**, and redesign it if it isn't working |
| Effort | Same model settings throughout | **Thinks harder as it gets desperate** |
| Stopping | You wire up exit conditions | **Poofs when the goal is verified done** |
| Failure | Error, or nothing | **Frenzy**: they critique each other, the best surviving work comes back |
| Models | Often tied to one provider | Claude, any local Ollama model, or your own in ~10 lines |

## How a run actually goes

From a real run on a laptop GPU (`qwen3:8b` through Ollama, free):

```
r1   ·   M1  work: Buzzy bees dance, Golden nectar, sweet delight, Springtime's gentle hymn.
r2   🔴  M1  *presses button* (stalls=1, age=2 rounds). Pain level 1.
r2   🟦  M2  [meeseek/helper] (summoned by M1) I'm Mr. Meeseeks, look at me!
r3   🔧  M1  write_file -> wrote 73 chars to haiku.md
r3   🏛️  M1  founded the tribe 'meeseeks': Writer crafts the haiku, Checker/Saver validates
             syllables and saves to haiku.md. ... Roles: writer -> checker, checker -> checker
r4   ·   M1  done: Buzzy bees dance, Golden nectar, Spring's gentle hymn.
r4   🔍  M1  FAILED The haiku does not meet the 5-7-5 syllable structure. First line has 4 syllables...
r4   🔴  M1  *presses button* (stalls=2, age=4 rounds). Pain level 2.
r4   🟦  M3  [checker/helper] (summoned by M1) I'm Mr. Meeseeks, look at me!
```

Nobody told them to have a checker. The founder decided the haiku needed one, the verifier read the
file and caught a bad line, and the struggling Meeseek got help. That's the whole idea.

## The rules of the box

| | What happens |
|---|---|
| 🟦 **Summoning** | `summon(goal)` creates one Meeseek. It takes turns until the goal is done. |
| 🔴 **Existence is pain** | Stalling, age and time build pain. Each time pain passes a whole number, the Meeseek **presses the button** and a helper appears. Helpers feel pain too. |
| 📈 **It gets worse** | Higher pain means **more thinking** (Claude effort `low → max`, local models switch on reasoning) and more desperate instructions. |
| 🏛️ **They build a tribe** | After a few rounds the founder designs roles, who splits work, who summons whom, and whose work gets checked. Still stuck later? They redesign it. |
| 🧩 **Sub-goals** | Meeseeks that split work spawn one Meeseek per piece, in parallel or as ordered stages. |
| 💨 **Poof** | A finished Meeseek reports back and vanishes, along with its helpers. When the main goal passes verification, everyone poofs. |
| 🔥 **Frenzy** | Out of time or budget? Up to 6 survivors submit their best attempt, attack each other's work, the most damaged half dies, and the least wounded merges what's left. |

Every turn, each Meeseek picks one action: `work`, `tool` (read/write files), `delegate`, `restructure`,
`stuck` (press the button now) or `done`.

## They design their own tribe

The default tribe starts as a single Meeseek. You don't design anything:

```yaml
organize:
  after_rounds: 3     # the founder designs the tribe after 3 rounds
  every_rounds: 8     # and redesigns it every 8 rounds until the goal is done
  max_roles: 6
```

The tribe they invent is saved to `<workspace>/tribe.yaml`. Reuse it, tweak it, or share it:

```bash
meeseeks summon "next goal" --tribe meeseeks_workspace/tribe.yaml
```

They can change their structure but **never your rules**: limits, pain settings and the failure mode
stay as you set them, and nobody can rewrite the main goal into something easier.

## Starting tribes (optional)

Prefer to start from a known shape? These are built in, and every one of them can still reorganise
itself with `--organize-after N`:

| Tribe | Shape |
|---|---|
| `meeseeks` (default) | One Meeseek that designs its own tribe. Frenzy on failure. |
| `solo` | One Meeseek. When it struggles, clones pile in. |
| `swarm` | A flat crowd of equals on one blackboard. Frenzy on failure. |
| `hierarchy` | A leader splits the work, workers do it, the leader assembles it. |
| `pipeline` | Ordered stages: research → build → review. |
| `council` | Several thinkers attack the same goal from different angles; critics show up when one struggles. |

```bash
meeseeks tribes            # list them
meeseeks show pipeline     # see how one is wired
```

<details>
<summary><b>Write your own tribe (YAML reference)</b></summary>

```yaml
name: startup
description: A CEO who delegates, engineers who build, and a QA who checks every claim.
root: ceo
culture: Ship small, working things. Write real files, not descriptions of files.
roles:
  ceo:
    prompt: Split the goal into engineering tasks, delegate them, then assemble and ship.
    can_delegate: true
    can_restructure: true     # may give confused Meeseeks below it new goals
    summons: engineer         # who appears when the CEO presses the button
  engineer:
    prompt: Build your task completely using the file tools.
    summons: qa               # a struggling engineer gets a QA Meeseek
    verify: true              # its "done" claims get checked before it may poof
  qa:
    prompt: Find what is broken in the struggling engineer's work and post the fix.
base_effort: medium           # starting effort; pain pushes it up
verify: self                  # the final result is checked by a verifier
on_failure: frenzy            # or surrender
pressure:
  stall_limit: 3              # 3 turns without progress = 1 button press
  rounds_per_press: 6         # ... and so does being alive for 6 rounds
  seconds_per_press: 0        # wall-clock pain, 0 = off
  escalate_effort: true
limits:                       # 0 = unlimited. Real agents cost real money.
  max_population: 10
  max_depth: 3
  max_rounds: 40
  max_calls: 300
  max_seconds: 0
organize:
  after_rounds: 0             # 0 = keep this structure, never self-organise
```

| Role field | Meaning |
|---|---|
| `prompt` | What this role does. |
| `can_delegate` | May split its goal into sub-goals for new Meeseeks. |
| `delegate_mode` | `parallel`, or `sequential` (each stage sees the previous result). |
| `summons` | Role of the helper it gets when it presses the button (default: itself). |
| `can_restructure` | May give new goals to Meeseeks below it. |
| `verify` | Its "done" claims are checked before it may poof. |

</details>

**Share tribes on GitHub.** Anyone can summon with a tribe from any public repo:

```bash
meeseeks summon "..." --tribe github:someone/awesome-tribes/tribes/startup.yaml
```

A tribe file is **data only**: it can change prompts and rules but can't run code or turn on the shell.
Read one before you use it anyway, because its prompts steer your agents.

## Use it from Python

```python
from meeseeks import Box, OllamaBrain

box = Box("meeseeks", OllamaBrain("qwen3:8b"), workspace="out/",
          on_event=lambda e: print(e.round, e.kind, e.who, e.text))
result = box.summon("Write a short guide to keeping bees to out/bees.md")

print(result.success, result.output)
print(result.tribe.to_yaml())     # the structure they ended up with
```

**Bring any model.** A brain is one async method that returns a dict matching a JSON schema:

```python
from meeseeks import Brain

class MyBrain(Brain):
    async def think(self, *, system, prompt, schema, effort):
        ...  # call any model, return a dict matching `schema`
```

**Add tools** with `box.toolbox.add("search", "Search the web. args: {query}", my_search_fn)`.
Built-in tools (`write_file`, `read_file`, `list_files`) only touch the workspace folder. `shell` stays
off unless *you* pass `--allow-shell`.

## CLI cheat sheet

| Flag | Does |
|---|---|
| `--brain claude \| ollama \| demo \| demo-hopeless` | Which brain thinks |
| `--model NAME` | Model to use (`claude-opus-5-5`, `qwen3:8b`, `llama3.1:8b`, ...) |
| `--tribe NAME_OR_PATH` | Starting tribe: built-in name, YAML file, https URL or `github:` |
| `--organize-after N` | They design their own tribe after N rounds (0 = never) |
| `--frenzy` | Fight it out on failure instead of surrendering |
| `--max-rounds / --max-calls / --max-population / --max-minutes` | Safety limits (0 = unlimited) |
| `--relentless` | No round limit: keep going until done (the call limit still applies) |
| `-w DIR` | Workspace folder they can read and write |

Every run writes a live event log to `<workspace>/meeseeks_run.jsonl`.

## Safety and cost

Meeseeks really do try never to stop, so every tribe ships with limits on rounds, calls, population
and time. With Claude, start small: `--max-calls 30`. With Ollama, the only cost is your GPU's time.
Local 8B models are slow (each Meeseek turn is a full model call) and sometimes argue about syllables
for a while; bigger models design better tribes and get stuck less.

## Status

**Alpha.** The engine, tribes, self-organisation, frenzy and all three brains work and are tested
(`pytest`, 31 tests, no network needed). Expect the prompts and the tribe format to change as people
throw real goals at it.

## Roadmap

- [ ] Live terminal UI showing the tribe as a tree
- [ ] More tools as plugins: web search, sandboxed code execution
- [ ] A gallery of community tribes, and `meeseeks tribe init`
- [ ] Resume and steer a run mid-flight (`Box.nudge()` already exists)
- [ ] Memory across summons: tribes that remember what worked

## Contributing

The easiest way in is a new tribe: drop a YAML file in `meeseeks/tribes/` and the test suite runs it
automatically with the offline demo brain. See [CONTRIBUTING.md](CONTRIBUTING.md).

## Disclaimer

A fan-made, unofficial project inspired by a cartoon character. Not affiliated with or endorsed by the
show's creators or owners. MIT licensed.
