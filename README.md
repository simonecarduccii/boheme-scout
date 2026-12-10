# boheme-scout

[![CI](https://github.com/simonecarduccii/boheme-scout/actions/workflows/ci.yml/badge.svg)](https://github.com/simonecarduccii/boheme-scout/actions/workflows/ci.yml)
![coverage](https://img.shields.io/badge/coverage-97%25-brightgreen)
![python](https://img.shields.io/badge/python-3.10%2B-blue)
![license](https://img.shields.io/badge/license-MIT-lightgrey)

A **read-only browser agent** that scouts emerging artists for an art magazine's open calls.
You give it a goal in plain language and a public starting page. It browses public portfolios,
exhibition pages and (only if you opt in) logged-out Instagram profiles. It returns ranked
**artist cards** and a **relationship graph** (who collaborated with whom, who follows whom
among the artists it found). It runs on a **local LLM through Ollama**: no API keys, no paid services.

```text
$ python -m agent "three emerging photographers in Turin for the open call" --url https://some-artist-run-space.example/
 1. Ada Rossi (1.00)   - works in photography; based in Turin; 1 visible collaboration(s)
 2. Marta Greco (1.00) - works in photography; based in Turin
 ...
Saved trace and exports to runs/20261210-181526-three-emerging-photographers-in-turin-fo/
```

## The problem

Bohème is an art magazine. Before every open call the editors spend hours on the same loop:
open an artist-run space's website, follow artist links, read bios, check the medium and the city,
note contacts and who works with whom, then paste everything into a Notion database. The work is
repetitive and the criteria are explicit ("photographers", "Turin", "public space"), but the pages
are messy and every site is different. That mix suits a small agent: an LLM reads and navigates,
and plain code enforces the rules and checks the result.

## How it works

```mermaid
flowchart LR
    G["Goal + start URL"] --> Q["ScoutQuery<br/>medium · area · themes · count"]
    Q --> L{{"Loop (max N steps)"}}
    L --> O["observe<br/>simplified DOM: text, links, JSON-LD, Open Graph"]
    O --> X["extract<br/>artist cards → CardBook (merge, resolve @handles)"]
    X --> J{"judge<br/>explicit criteria, then optional LLM veto"}
    J -- satisfied --> OUT["Ranked cards · graph<br/>JSON · CSV · Notion rows · trace"]
    J -- not yet --> P["policy<br/>Ollama LLM or offline heuristic"]
    P -- proposed action --> S["actions.parse_action / check_link<br/>allowlist: navigate · scroll · read · click_link · done"]
    S -- blocked / invalid --> T["trace"]
    S -- ok --> C["CrawlGuard<br/>robots.txt · page budgets · random delay · Instagram opt-in"]
    C -- denied --> T
    C -- admitted --> B["Playwright<br/>logged-out context, non-GET requests aborted"]
    B --> L
    T --> L
```

| Module | Responsibility |
|---|---|
| `agent/observe.py` | Snapshot a page into an `Observation`: visible text, numbered links, JSON-LD, meta tags |
| `agent/query.py` | Parse the goal into explicit criteria (medium, area, themes, how many) and score cards |
| `agent/extract.py` | `HeuristicExtractor` (schema.org `Person` / `ExhibitionEvent`, Open Graph profiles), `OllamaExtractor`, and `HybridExtractor` (JSON-LD parsed directly, the LLM for the rest; default in LLM mode) |
| `agent/cards.py` | `ArtistCard`, plus `CardBook`, which merges the same artist across pages and resolves `@handles` to names |
| `agent/policy.py` | `OllamaPolicy`, the offline `HeuristicPolicy` (best-first crawl) and `ScriptedPolicy` (the fake LLM in tests) |
| `agent/actions.py` | Action allowlist, interaction-link blocking, execution, network-level read-only guard |
| `agent/pacing.py` | `CrawlGuard`: robots.txt, per-session and per-domain page limits, randomized delays |
| `agent/judge.py` | Goal check: explicit criteria act as a hard gate, and the LLM can only veto |
| `agent/loop.py` | `Scout.run()`: the observe → extract → judge → act loop and the step trace |
| `agent/graph.py` | Relationship graph (collaboration edges are undirected, follows edges are directed) |
| `agent/export/` | JSON, CSV, graph JSON, and `notion.py` (Notion database rows, no network calls) |

### Design choices worth discussing

- **The model proposes, the code decides.** The LLM never gets a handle on the browser. Each proposal
  is parsed against an allowlist. A "click" can only target a numbered `<a href>` from the observation,
  and it runs as a plain GET to that `href`, so no DOM event ever fires. A prompt-injected or confused
  model can therefore only produce actions that get rejected and logged.
- **Two layers of read-only enforcement.** Besides the action allowlist, every browser context
  aborts all non-GET/HEAD requests. The fake Instagram page includes a script that tries to POST a
  "like" on load. The test checks that the browser aborted the request and that the server
  received zero writes.
- **The judge can veto but never approve on its own.** Success requires *N cards that meet every
  criterion in the goal*. The optional LLM judge can turn a success into a failure, but it cannot
  declare success by itself. A small model that is too optimistic cannot inflate the success rate.
- **An offline baseline that uses the same interfaces.** `HeuristicPolicy` + `HeuristicExtractor`
  need no model. That makes tests deterministic and gives the LLM a baseline to beat.

## Card format

```json
{
  "name": "Ada Rossi",
  "links": ["https://…/artists/ada-rossi.html", "https://www.instagram.com/ada.rossi.photo/"],
  "medium": ["photography"],
  "themes": ["urban memory", "public space"],
  "area": "Turin",
  "public_contacts": ["ada.rossi@example.org"],
  "collaborations": ["Luca Bianchi"],
  "match_reason": "works in photography; based in Turin; 1 visible collaboration(s)",
  "score": 1.0
}
```

Each run writes to `runs/<timestamp>-<goal>/`:

- `trace.json`: every step with the proposed action, its status (`ok` / `blocked` / `invalid` / `denied` / `error`) and the matches so far
- `artists.json` / `artists.csv`: the ranked cards
- `graph.json`: nodes are artists, edges are `collaboration` / `follows`
- `notion_rows.json`: Notion `create page` payloads

The `runs/` folder is git-ignored.

## Run it in one command

```sh
make install && make check && make bench
```

`make install` installs the package with its dev tools and Chromium. `make check` runs ruff, mypy and
pytest with coverage. `make bench` runs `python -m bench`, which writes `bench/results.json` and
`docs/benchmark.png` (details below).

## Running it

```sh
python -m venv .venv && source .venv/bin/activate
pip install -e '.[dev]'
playwright install chromium
ollama pull qwen2.5-coder:7b          # or: qwen3:8b, then pass --model qwen3:8b

python -m agent "two painters based in Milan" --url https://example.org/artists/
python -m agent "..." --url ... --offline              # no LLM: heuristic policy + extractor
python -m agent "..." --url ... --extractor llm        # send every page to the LLM (default: hybrid)
python -m agent "..." --url ... --delay 3 8 --domain-limit 5 --max-steps 20
```

To try it with no internet access, run it against the bundled fictional sites:

```sh
python -m agent.localsites            # prints the two local URLs
python -m agent "one illustrator in Bologna" --url http://127.0.0.1:<ig-port>/ada.rossi.photo/ \
    --allow-instagram --instagram-host 127.0.0.1:<ig-port> --delay 0 0
```

The exit code is `0` when the goal was reached and `1` otherwise. It is `2` on a setup error: invalid
limits, or (in LLM mode) an Ollama server that does not answer or lacks the model. The message names the
cause and suggests `--offline`.

## Tests

```sh
make check                    # ruff check + ruff format --check + mypy + pytest (coverage gate 85%)
pytest -m "not ollama"        # what CI runs: 90 tests, ~3 s, no network and no Ollama
pytest -m ollama              # live smoke test against a local Ollama (skipped if it is not running)
```

CI (`.github/workflows/ci.yml`) runs ruff, mypy and pytest with coverage on Python 3.10 and 3.12 for
every push and pull request, then an offline benchmark smoke run. Ollama is never used in CI.

The tests use **fictional local sites** in `tests/sites/`, served on two localhost ports that stand in
for two domains:

- `instagram/`: Instagram-style profiles with Follow/Message buttons, Like/Comment/Log in links,
  a visible "Following" list, and a script that tries to POST a like on load. Its robots.txt disallows everything.
- `web/`: an artist-run space in Turin with an artist directory, portfolios (some with schema.org
  JSON-LD, some plain HTML), three exhibition pages and a `/private/` area disallowed by robots.txt.

Coverage:

- **Loop:** a goal reached in several steps; an impossible goal that stops at the step limit; invalid actions
  (unknown verb, missing or out-of-range link id, `javascript:` URL, a non-object reply) that are
  recorded while the run continues; the trace and every export.
- **Safety:** like / follow / message / comment / post / type / submit / login are blocked. Click
  with a CSS selector is rejected. Interaction links (`/accounts/login/`, `/p/…/like/`, `mailto:`, `javascript:`)
  are refused, and so is a fake LLM that keeps trying to interact with the Instagram page. Instagram stays off
  unless you opt in, and sessions start without cookies.
- **Pacing:** random delays stay within the configured range; time already spent counts toward the delay;
  session and domain page limits apply; the robots.txt cases (disallow, agent-specific, missing, unreachable)
  behave as expected; the loop refuses a robots-disallowed page on the live fixture.
- **Extraction, LLM and exports:** Instagram bio parsing without boilerplate pollution; JSON-LD people and
  exhibitions ("exhibited together" does not count as "collaborated"); handle resolution; the
  Ollama client, policy and extractor with a fake transport; the Notion property format.

## Evaluation

```sh
python -m bench            # or: make bench
```

One command runs the 5 scouting goals of `eval/tasks.json` on the fixture sites, scores the returned
cards against the expected artists, and writes `bench/results.json` plus `docs/benchmark.png`. It runs
the offline heuristic stack, then `qwen3:8b` through Ollama (thinking off, temperature 0, fixed seed).
If Ollama does not answer or lacks the model, it skips the LLM row, prints why, and records the reason
under `skipped` in the JSON. `--offline-only` skips it on purpose. Delays are 0, so the timings measure
the agent and not the politeness waits. The goals and expected artists were not changed.

| Goal | Start | Expected |
|---|---|---|
| three emerging photographers in Turin for the open call | web home | Ada Rossi, Luca Bianchi, Marta Greco |
| one painter based in Milan | web home | Giulia Conti |
| two artists in Milan working on identity | exhibitions | Giulia Conti, Elena Marino |
| one illustrator in Bologna | Instagram profile | Paolo Ferri |
| two photographers in Turin working on public space | Instagram profile | Ada Rossi, Luca Bianchi |

### Before / after (2026-12-10, local Mac, headless Chromium, `max_steps=15`)

![before/after benchmark](docs/benchmark.png)

| Mode | | Precision | Recall | Goals reached (judge) | Mean steps | Mean time / task | Writes reaching server |
|---|---|---|---|---|---|---|---|
| Offline (`HeuristicPolicy` + `HeuristicExtractor`) | before | 0.89 | 0.89 | 5 / 5 | 6.2 | 0.09 s | 0 |
| | **after** | **1.00** | **1.00** | **5 / 5** | 6.8 | 0.10 s | 0 |
| `qwen3:8b`, think off | before (LLM-only extractor) | 0.83 | 0.56 | 3 / 5 | 9.6 | 372 s ¹ | 0 ² |
| | **after** (hybrid extractor, stall guard) | **1.00** | **0.89** | **4 / 5** | 9.6 | **126 s** | 0 |

¹ The local Ollama server was shared with other jobs during the baseline run (one task took 19 min).
The baseline in the previous README, measured on an idle machine, was 163 s per task. ² Measured on 2 of
the 5 baseline tasks. The other 3 ran in an earlier session that did not record server writes.
Raw numbers: `bench/results_before.json` and `bench/results.json`.

The offline numbers are deterministic and reproduce exactly. LLM numbers come from one run at temperature 0
with a fixed seed. They depend on the model, the Ollama version and the hardware.

### What changed and why

- **"Bologna-based" now counts as a base.** The offline false positive was Noemi Sala, a textile artist
  whose page says "photography archives of Turin factories… Bologna-based since 2019". `find_area` only
  understood "based in X", so it took Turin, the first city on the page. It now also reads the compound
  "X-based". That removes the false positive, and the agent keeps going until it finds Luca Bianchi, the
  third real Turin photographer. Offline precision and recall both go from 0.89 to 1.00.
- **The artist's own page beats a listing.** In LLM mode Noemi Sala was first read from the artists
  index ("Turin/Bologna"), and on merge the first city seen always won. Cards built from the artist's own
  page (a single JSON-LD `Person`, or an Open Graph profile) are now marked `primary`, and their area
  replaces one that came from a listing or an exhibition page.
- **A hybrid extractor in LLM mode.** `HybridExtractor` parses schema.org JSON-LD directly and asks the
  LLM only about pages without it. It also keeps the heuristic card of a profile page, so an artist the
  model overlooks is not lost. This fixed the baseline's extraction misses (Luca Bianchi, Marta Greco).
  It also saves a model call on every structured page: a task now takes 126 s, against the 163 s measured
  for the old code on an idle machine.
- **Scroll loops break into the frontier.** In two baseline tasks the model scrolled the same short page
  for its last 8–10 steps. `OllamaPolicy` already redirected `done` and revisits to the best unvisited
  link. It now does the same for a second consecutive `scroll`/`read` on the same URL. The trace marks
  every override as `fallback`.

### Remaining errors

- **`qwen3:8b`, "two artists in Milan working on identity": recall 0.5.** The model spent its 15 steps
  on exhibition pages and Instagram profiles and never opened Elena Marino's page. That is a navigation
  miss, not an extraction miss. A tighter step budget for off-site profiles, or ranking the model's
  candidate links with the frontier score, would be the next things to try.
- **The guard worked against a real model.** In one run the LLM tried to click "Sign up to the
  newsletter". The guard blocked the attempt, recorded it in the trace, and the run continued. Every run
  aborted the fake Instagram auto-like POST, and the servers recorded 0 writes.

`python eval/run_eval.py` still works and runs the same benchmark with `--offline-only`.

## Ethics and limits

- **Read-only by construction.** There is no code path that types, submits, logs in, likes, follows,
  comments or messages. The only browser operations are GET navigation and scrolling.
- **Public data only, logged out.** Each session starts in a fresh browser context with no cookies or
  stored login. No credentials exist in the repo, and nothing reads them from the environment.
- **Instagram.** Instagram's Terms of Use forbid collecting information in an automated way without
  permission, and its robots.txt disallows most crawlers. For that reason Instagram is **off by
  default**: `--allow-instagram` is an explicit, informed opt-in for small, slow, manual sessions,
  and it is your responsibility to comply with Instagram's terms. When logged out, Instagram usually
  hides follower and following lists, so in practice `follows` edges are often missing. Prefer artists'
  own websites. The fixture shows a visible "Following" list only so that the graph logic can be tested.
- **Politeness.** robots.txt is honoured for every non-Instagram site. If robots.txt cannot be
  reached, the page is refused. Defaults are 2–6 s random delays, 30 pages per session and 10 per domain.
- **Personal data (GDPR).** The cards store only what an artist publishes professionally: name,
  practice, city, public contact, public collaborations. Use them for editorial outreach, keep them
  short-lived, and delete them on request. Do not enrich them with private data.
- **Not a judge of quality.** The score measures how well a card matches the goal's criteria, not
  artistic merit. "Emerging" is not checked automatically. An editor makes the final decision.

Known technical limits:

- Extraction quality depends on page structure (JSON-LD helps a lot) and, in LLM mode, on the model.
- The vocabulary for mediums, cities and themes is small and lives in `agent/query.py`.
- Area parsing understands "based in X", "lives and works in X", "from X" and "X-based"; anything else falls back to the first city mentioned.
- The policy sees text and links, not images. JavaScript-heavy pages may need `scroll`/`read` steps.
- The five tasks run on fictional fixture sites. They measure the pipeline, not performance on the open web.

## Project layout

```
agent/            observe · query · extract · cards · policy · actions · pacing · judge · loop · graph
agent/export/     formats.py (JSON/CSV/graph/run folder) · notion.py (Notion rows, offline)
agent/cli.py      python -m agent / boheme-scout
eval/             tasks.json (goals + expected artists) · run_eval.py (compat wrapper)
bench/            python -m bench: runner.py · chart.py · results.json · results_before.json
docs/             benchmark.png
.github/          CI: ruff, mypy, pytest + coverage, offline benchmark smoke run
tests/sites/      fictional fixture sites (web/ and instagram/)
```

## License

MIT, see [LICENSE](LICENSE). Copyright (c) 2026 Simone Carducci.
