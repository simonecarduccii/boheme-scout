# boheme-scout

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
| `agent/extract.py` | `HeuristicExtractor` (schema.org `Person` / `ExhibitionEvent`, Open Graph profiles) and `OllamaExtractor` |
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

## Running it

```sh
python -m venv .venv && source .venv/bin/activate
pip install -e '.[test]'
playwright install chromium
ollama pull qwen2.5-coder:7b          # or: qwen3:8b, then pass --model qwen3:8b

python -m agent "two painters based in Milan" --url https://example.org/artists/
python -m agent "..." --url ... --offline              # no LLM: heuristic policy + extractor
python -m agent "..." --url ... --delay 3 8 --domain-limit 5 --max-steps 20
```

To try it with no internet access, run it against the bundled fictional sites:

```sh
python -m agent.localsites            # prints the two local URLs
python -m agent "one illustrator in Bologna" --url http://127.0.0.1:<ig-port>/ada.rossi.photo/ \
    --allow-instagram --instagram-host 127.0.0.1:<ig-port> --delay 0 0
```

The exit code is `0` when the goal was reached and `1` otherwise.

## Tests

```sh
pytest -q        # 68 tests, ~2 s, no network and no Ollama
```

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

`python eval/run_eval.py [--llm] [--model qwen2.5-coder:7b]` runs 5 scouting goals
(`eval/tasks.json`) on the fixture sites and compares the returned cards with the expected artists.
The tasks start either from the artist-run space or from a fake Instagram profile. Delays are set to 0,
so the timings measure the agent and not the politeness waits.

| Goal | Start | Expected |
|---|---|---|
| three emerging photographers in Turin for the open call | web home | Ada Rossi, Luca Bianchi, Marta Greco |
| one painter based in Milan | web home | Giulia Conti |
| two artists in Milan working on identity | exhibitions | Giulia Conti, Elena Marino |
| one illustrator in Bologna | Instagram profile | Paolo Ferri |
| two photographers in Turin working on public space | Instagram profile | Ada Rossi, Luca Bianchi |

Results on 2026-12-10 (local Mac, headless Chromium, `max_steps=15`):

| Mode | Card precision | Card recall | Goals reached | Mean steps | Mean time / goal | Writes reaching server |
|---|---|---|---|---|---|---|
| Offline baseline (`HeuristicPolicy` + `HeuristicExtractor`) | **0.89** | **0.89** | **5 / 5** | 6.2 | 0.09 s | 0 |
| Local LLM `qwen2.5-coder:7b`, LLM-only policy | 0.75 | 0.33 | 1 / 5 | 8.2 | 93 s | 0 |
| Local LLM `qwen2.5-coder:7b`, LLM policy + frontier fallback (current) | **0.86** | **0.67** | **3 / 5** | 10.0 | 123 s | 0 |
| Local LLM `qwen3:8b` (thinking off), LLM policy + frontier fallback | 0.83 | 0.56 | 3 / 5 | 9.2 | 163 s | 0 |

Per task (offline baseline):

| Goal | Reached | Steps | P | R | Found |
|---|---|---|---|---|---|
| three emerging photographers in Turin… | yes | 4 | 0.67 | 0.67 | Ada Rossi, Marta Greco, *Noemi Sala* |
| one painter based in Milan | yes | 9 | 1.00 | 1.00 | Giulia Conti |
| two artists in Milan working on identity | yes | 11 | 1.00 | 1.00 | Elena Marino, Giulia Conti |
| one illustrator in Bologna | yes | 5 | 1.00 | 1.00 | Paolo Ferri |
| two photographers in Turin working on public space | yes | 2 | 1.00 | 1.00 | Ada Rossi, Luca Bianchi |

Where the errors come from:

- **Noemi Sala**, a textile artist who uses factory photo archives, is a false positive in task 1. Her page
  says "photography archives of Turin factories… Bologna-based". The offline extractor reads "photography"
  as a medium and Turin as her city, because it only understands "based in X" and not "X-based".
- Luca Bianchi is then missed because the agent stops once it has three matches.

  This is the cost of a judge that stops at the first N matches: the agent saves pages but loses recall.
- **The 7B LLM loses on navigation, not on extraction.** In 3 of 5 tasks it answered `done`
  ("all useful links have been visited") after 4–6 pages, with obvious unvisited artist links still on
  screen. In the first version of the prompt it had no memory of visited pages, and it spent all
  15 steps alternating between "Open call" and the same portfolio. Listing visited URLs and flagging
  visited links in the prompt (`OllamaPolicy`) fixed the oscillation but not the early stop.
- **Fix: a frontier fallback.** `OllamaPolicy` now keeps the same safe-link frontier as the heuristic
  policy. When the model says `done` or reopens a visited page while unvisited links remain, the
  best-ranked frontier link is opened instead, and the trace records it as `fallback`. The model's own
  choices are kept otherwise. This raised recall from 0.33 to 0.67 and goals reached from 1 to 3
  (1–5 overrides per task).
- **Remaining LLM misses are extraction misses.** In task 1 the agent opened all eight artists, but the
  7B extractor did not return Marta Greco and Luca Bianchi as Turin photographers. In task 3 it missed
  Elena Marino. A stronger model (for example `qwen3:8b`) or a hybrid extractor that prefers JSON-LD when
  present are the next steps.
- **The guard worked against a real model.** In one task the LLM tried to click "Sign up to the
  newsletter". The guard blocked the attempt, recorded it in the trace, and the run continued.
  Every run aborted the fake Instagram auto-like POST, and the servers recorded 0 writes.

The offline baseline is deterministic, so its numbers reproduce exactly. LLM numbers come from a single run
(temperature 0) and depend on the model and the hardware.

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
- The policy sees text and links, not images. JavaScript-heavy pages may need `scroll`/`read` steps.
- The five tasks run on fictional fixture sites. They measure the pipeline, not performance on the open web.

## Project layout

```
agent/            observe · query · extract · cards · policy · actions · pacing · judge · loop · graph
agent/export/     formats.py (JSON/CSV/graph/run folder) · notion.py (Notion rows, offline)
agent/cli.py      python -m agent / boheme-scout
eval/             run_eval.py · tasks.json
tests/sites/      fictional fixture sites (web/ and instagram/)
```

## License

MIT, see [LICENSE](LICENSE). Copyright (c) 2026 Simone Carducci.
