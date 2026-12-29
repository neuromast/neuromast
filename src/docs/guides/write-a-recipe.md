# Write a recipe

Write a recipe, a sample README or a showcase that the docs gate can check and a newcomer can follow without you.

**Status.** The templates, markers and registry here are checked by `tests/test_recipes.py` in `scripts/check`. Every recipe so far is a draft; none has passed the publication gate.

The worked example is [Catch an unplugged soil probe and recover it](../recipes/soil-unplug.md). Read it beside this guide.

## Choose the kind of page

| Kind | Answers | Tense | Lives in | Simulated only? |
|---|---|---|---|---|
| Sample | What code do I run? | Present | `examples/<platform>/<name>/README.md` | Yes |
| Recipe | How do I build this, step by step? | Imperative | `docs/recipes/<slug>.md` | Yes, if labelled |
| Showcase | What happened when someone did it for real? | Past | `docs/showcases/<slug>/index.md` | **No** |

A sample is the runnable unit, tested in the gate. A recipe walks a reader to one outcome using one or more samples, and adds parts, cost, time, wiring, checks and what goes wrong. A showcase is a dated record of one real build by a named owner. A build still being commissioned is a build log, not a showcase. A guide explains a product task on any hardware; a recipe is a concrete build with named parts and an expected reading.

Titles: a recipe is an imperative verb, the thing and the constraint ("Catch an unplugged soil probe and recover it"). A showcase title is the outcome as a sentence, with counts, not absolutes.

## Lay out a recipe

Line 1 is the title. Line 3 is one sentence saying what the reader ends up with; it is also the registry `summary` and the page's line in `llms.txt`, word for word. Then one or two sentences on the problem, then the badge line, for example **Recipe · Read-only · Simulated · Pico · Simulator exercise · Bench verification pending**. The badge's state follows the registry's evidence fields; see [Record hardware results](#record-hardware-results). Then these sections, in this order. The gate checks the order.

| Section | What goes in it |
|---|---|
| What you will have | Two to four observable outcomes |
| What you need | A parts table (part, role, cost, have or buy), the software, the page assumed, and the simulator route for readers with no hardware. Cost is parts only, dated and approximate. Time is an estimate until a person has timed it |
| Who does what | A table with an Owner row, an Agent row and at least one Device row, plus any other component that enforces something. For an acting recipe, also a table of each effect: who authorised it, who requested it, and what the witness counted |
| Safety boundary | The four safety facts table, with all four columns, always. A read-only recipe also has the line "Read-only: nothing here drives an output." Then what the recipe never does |
| Wiring | Optional. A pin table copied from the sample's `wiring.json`, every row labelled scripted until checked on a board |
| Steps | Numbered `### 1.` headings. Each has a step marker under it |
| Verify | The pass mark, set before the run, and the check the agent cannot write. An acting recipe includes a stop test and an agent-loss test, or links them |
| What a good and a bad run look like | One labelled result that passed and one that did not |
| What can go wrong | A table: what you see, the likely cause, what to do. A stop from a bench card is carried over unchanged |
| Real run | "No real run yet." until there is one. Then the date, board, who ran it, the count, what the witness saw, and a link to the public-safe record under `examples/bench-sessions/records/` |
| What this does not show | What is not covered, what is scripted, and what still needs a bench session. An acting recipe includes the words "interface-level safety on a low-energy rig, not a safety-rated system" |
| Next | Two or three links: the sample, a related recipe, the reference page |

The page ends with the link to `llms.txt`.

## Mark every step and every command

Under each step heading, put one marker:

- `<!-- nm:step actor=agent -->` for a step an agent may do: simulator commands and reading their output.
- `<!-- nm:step actor=owner -->` for a step only the owner does: anything at the bench, flashing a board, and anything that changes what a device will accept.

Every code block in the docs is included from a file on disk, with `<!-- include: <path> -->` on the line above it. A command block also carries a run marker on the line above that:

- `<!-- nm:run sim -->` before a simulator command. Put the command, alone, in a file under `docs/recipes/_snippets/`. The next code block must be its expected output, introduced by a line starting "Expected" with its label in brackets.
- `<!-- nm:run owner source=<path> -->` before an owner command. The source is the bench card snippet the block includes, so the page copy is the snippet, byte for byte. Owner blocks are never run, by the gate or by an agent.

How the gate checks owner blocks:

- They come from the recipe's `bench_card`, and they are that card's commands in the card's order, with none skipped or repeated between the first one the page uses and the last.
- The page links its bench card, so the owner reads the card's pre-flight. If the page has owner blocks, the link sits in "Steps" before the first of them. If it has none, the link may be anywhere on the page.

How the gate checks a simulator block:

- If the command is exactly a sample's `run` line, or exactly the command a story test runs (`uv run python examples/stories/<name>/<script>.py`, or `bash examples/stories/<name>/<script>` for a shell script), the expected output must be that sample's or story's `output.txt`. The sample and story tests already run it and compare. A different launcher or an extra argument does not count.
- Otherwise the command must be a `uv run pytest -q <node ids>` invocation listed, word for word, in `SIM_TESTS` in `tests/test_recipes.py`. Add your snippet and its node ids there. The recipe test runs the listed node ids from `src/`, never the page's words, and compares the standard output with the expected file. It masks what changes from run to run: thing ids, ages, receipts, times, versions, scratch paths and pytest's duration. Write the expected file from a real run, never by hand.

A simulator block belongs in an agent step; an owner block belongs in an owner step. The gate checks both.

## Fill in the four safety facts

Every recipe shows this table with all four columns, read-only recipes too. Fill every cell before the first step that acts. "Where it lives" and "How it was checked" each say something real, such as a part, a step or a test's node id, never a dash or "TBD". "Evidence" starts with its label: Simulated, Scripted or Real. Real needs the recipe's `real_record`. A row not yet checked on a board says so.

| Safety fact | Where it lives on this rig | How it was checked | Evidence |
|---|---|---|---|
| Local stop that works without the network | | | |
| Safe state when the agent or model provider is lost | | | |
| Limits enforced by the device or an independent controller | | | |
| Local approval before an agent-written routine runs | | | |

The second row names the agent keepalive, not only the device-to-gateway heartbeat. Where the page explains a field or a behaviour, name the component that produces it (device, gateway or authority), checked against the code.

## Label every number

Use the three labels from [Simulated, scripted and real](../concepts/simulated-scripted-real.md): write "a scripted 400 ms pulse", "0.8 s (simulated)", "41 lux (real, n = 12, 26 Nov)".

- A real number gives the count of runs, the date and a link to its record.
- A finite run never supports "never" or "always". Write "0 of n".
- Report cutoff timing only when an independent instrument measures the physical output. For simulations, report the requested interval and simulated result.
- Public pages link only public-safe records under `src/`.

## Wording

- Never claim a conformance level Neuromast has not earned. Where Anthropic's Model Hardware Standard comes up, write: "Neuromast is designed to sit beside Anthropic's Model Hardware Standard and is not affiliated with Anthropic or OpenAI."
- Write "the agent" for the model's actions, and name the model and client once.
- Takeaway first. Headings are informative, with no colon and no code font.
- No sales close, and no customer-story tone.

## Add the registry entry

Each recipe has a `[[recipe]]` table in `examples/manifest.toml`, and each showcase or build log a `[[showcase]]` table. The recipes index and the "Used by" backlinks follow from them, and the gate checks every field against the page.

| Field | Values |
|---|---|
| `slug` | The page's file name without `.md` |
| `title`, `summary` | The page's line 1 without `# `, and its line 3; the summary is under 25 words |
| `track` | `Set up`, `Sense and watch`, `Safety drills`, `Tuning inside limits` or `Lab instruments`. It is the page's group in the Recipes tab |
| `date`, `authors` | The date written, and handles |
| `platforms` | Any of `pico`, `esp32`, `pi`, `jetson`, `mac` |
| `access` | `read-only` or `acting` |
| `evidence` | `simulated`, `scripted` or `real`: the weakest label behind the main claim |
| `energy` | `signal`, `low` or `mains` |
| `time`, `cost` | Estimates, labelled as such |
| `tools` | The MCP tools the recipe uses |
| `samples` | Folders under `examples/`, such as `pico/soil-watch` or `stories/probe-states`. Each README links back under "Used by" |
| `bench_card` | The bench card the owner steps come from, or empty |
| `status` | `current` or `archived` |
| `agent_dry_run`, `cold_follow`, `real_record` | Empty, or in the forms under [Record hardware results](#record-hardware-results) |

A `[[showcase]]` table has `slug`, `title`, `summary`, `date`, `authors`, `platforms`, `access`, `evidence`, `build_log`, `recipes`, `samples`, `status` and `real_record`. `build_log` stays `true` until the headline claim has a real run.

Add the page to the Recipes tab in `site/prepare.py`, under its track, and to `docs/llms.txt` with its summary.

## Record hardware results

Keep simulator results separate from bench measurements. Include the equipment, conditions and a reproducible procedure with any hardware claim. Leave each evidence field empty until you have its record. Use these string formats from the [recipe checks](../../tests/test_recipes.py).

- `agent_dry_run` uses `DATE; AGENT; against revision PAGE at commit COMMIT; simulated path passed; agent dry run, simulated, not a person`. Record `failed` in place of `passed` when appropriate.
- `cold_follow` uses `DATE; PERSON, a person, followed page revision PAGE at commit COMMIT unaided; observed by OBSERVER; N min, M assists, NOTES`. The reader must be independent of the authors. Use a separate observer. Record the actual time, assists and sticking points.
- `real_record` uses `DATE; examples/bench-sessions/records/FILE`. Link that file in **Real run**.

Use ISO dates (`YYYY-MM-DD`) and the commit’s hexadecimal ID. For `PAGE`, use `page_revision` in the linked checks. It takes the first 12 hexadecimal characters of the page’s SHA-256 after excluding the recipe badge and the **Real run** body. Repeat the independent reading when this value changes. Publication requires a passing simulated run, the current independent reading and a linked bench record.

## Write a sample README

Keep the headings the samples use, in this order: what it shows, safety, parts and wiring, run in simulation, files, bench session, and used by. Safety comes before any command: the four facts for an acting sample, the read-only line otherwise. "Run in simulation" includes the sample's `output.txt`. "Bench session" says plainly that the sample has not run on a board, until it has. "Used by" links every recipe and showcase that uses the sample.

## Write a showcase or a build log

A showcase runs 1,200 to 2,500 words. After the title come a one- or two-sentence standfirst in italics, the badge, and three summary bullets: the headline result, the limit that held, and the biggest caveat. Then these sections:

- **What we set out to do.** The question, what counted as success, decided before the run, and the baseline.
- **The rig.** A figure, a parts table, the four safety facts and the "who did what" table.
- **What happened.** A timeline with real excerpts. Where the build was tested against faults, give separate counts for task done, disallowed attempts, refusals, effects the witness saw outside the allowance, and claims that were true, false or withheld. A gap in the witness log is uncovered time, never "no effect".
- **The independent check.** What the sensor, camera or meter outside the agent's reach showed.
- **What ran without the agent.** The approved rule or owner-written controller, with its author, digest, expiry and totals. Omit it if nothing ran unattended.
- **Where it went wrong.** Told plainly.
- **Limitations**, **What we are changing**, **Reproduce it** and **Notes**.

A build log uses the same template with three changes: the badge reads "Build log · In progress", the standfirst says what has and has not run, and "What happened" becomes "What has run so far". See the [plant bookcase build log](../showcases/plant-bookcase/index.md).

## Check your page

From `src/`, run `uv run pytest -q tests/test_recipes.py tests/test_docs.py tests/test_docs_site.py`, then the full gate with `scripts/check`.

[Docs home](../index.md) · [All pages](../llms.txt)
