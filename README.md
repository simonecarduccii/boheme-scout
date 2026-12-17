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
pytest -m "not ollama"        # what CI runs: 156 tests, ~9 s, no network and no Ollama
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

For a real open-call walkthrough, see [Prova](docs/PROVA.md).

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

## Open-data scouting (Wikidata + Getty ULAN)

`python -m agent.opendata` is a second, browser-free scouting path. It collects contemporary visual
artists from open databases, works out which records describe the same person, enriches the profiles,
builds a relationship graph, scores each artist against an editorial profile and writes a **review
queue** JSON file for editors. It is read-only: no likes, follows or logins; it only sends
GET requests and read-only SPARQL queries. Nothing is written to Notion or to the Bohème admin: the queue is a file.

```sh
make data            # python -m agent.opendata fetch: Wikidata + 2,000 ULAN records into data/ (~1.5 h, polite pace)
make distractors     # python -m agent.opendata fetch-distractors: 600 ULAN-only records for the matching evaluation
make opendata-eval   # matching and affinity evaluations, held-out split, vs baselines
make opendata        # match + graph + review queue -> data/out/
make opencall        # example brief -> data/out/opencall/<date>-<title>/review_queue.{json,md}
```

### Daily use: one open call in, one review queue out

First try on a Mac, in Italian, on a real call (GFI #14, Premio Luigi Ghirri 2027): [`docs/PROVA.md`](docs/PROVA.md). `make prova` does the setup (venv, Ollama and `nomic-embed-text`, first data download) and writes the queue.

```sh
python -m agent.opendata opencall --brief briefs/example_open_call.md     # a .md/.txt file...
python -m agent.opendata opencall --brief "Fotografia e video, artiste/i in Italia, under 35"   # ...or plain text
```

**Reading the brief.** The brief can be free text or contain `Field: value` lines, in Italian or English. The fields read are `Tema/Theme`,
`Parole chiave/Keywords`, `Discipline`, `Area` and `Età/Age`. The parser understands disciplines (fotografia/photography, video, installazione,
performance, pittura, scultura, disegno, nuovi media, suono, tessile, ceramica, fumetto, incisione), area (Italy, Italian
cities and regions, Europe; "internazionale" means no place criterion) and age or career ("under 35", "fino a 35 anni",
"nati dopo il 1990", "emergenti", "mid-career").

**Requirements are filters.** Discipline, place and age stated in the brief are hard requirements, with one year of
tolerance on age. Ineligible artists never reach the queue.

**Two stages.**
1. Eligible artists are ranked on discipline, place and age, and the best 150 (`--shortlist`) move on.
2. For those 150, the command reads the **lead of their Wikipedia article** (English, then Italian) when they have one.
   Otherwise it uses the descriptions. It then scores the **theme**, which counts for 40% of the score, as much as discipline,
   place and age together:
   - *keywords*: whole-word match in the long text, worth 0.6. The matching sentence is quoted in the reason.
   - *embeddings*: `nomic-embed-text` through a local Ollama. The best sentence is compared with the brief's theme, and the
     cosine is calibrated against generic bios ("Italian photographer", "artista italiano"…). A sentence counts only if it is
     closer to the theme than any generic bio. The sentence is quoted.
   - With no long text, the theme is "not assessable" and gets a neutral 0.2, said explicitly in the reasons.
   Run without Ollama (`--no-embeddings`) or offline (`--no-text`) and the command still works, with keywords only.

**Date checks (do not trust one source).** Each shortlisted artist's birth year is compared with:
- the other source (ULAN);
- the year stated in the Wikipedia lead or in the Italian Wikidata description ("(Avellino, 1962)", "born 1962");
- the start of their work period (P2031);
- the earliest year of activity in the text (exhibitions, films, studies, prizes), which must not come before age 12;
- plausibility (at least 14 years old).

Inconsistencies are listed in `warnings` and shown as ⚠ in the Markdown. An age-restricted call needs a human
check before contact, so in that case flagged candidates are moved to the end of the queue. A known birth year outside
the call's range is excluded; the soft margin applies only to the ranking. Real cases found this way include a Wikidata birth year of 1992 for an artist whose debut was in 2000
and whose article says 1962, and a birth year of 2000 for a photographer active since 1980.

Output, in `data/out/opencall/<date>-<title>/`:

- `review_queue.json`: schema 1.0, in English. Each item adds `reasons_it`, `warnings` and `warnings_it`. The file also carries
  a `brief` object with what the parser understood and `semantic` (the embedding model used).
- `review_queue.md`: the readable report **in Italian** for Bohème's editors. It shows how the brief was read, then for each candidate
  the score, birth year, reasons, date warnings and links to Wikidata, ULAN and Wikipedia.

[`briefs/example_open_call.md`](briefs/example_open_call.md) is a fictional but realistic example. It is not a real Bohème call.
On the current data, with Ollama, the first run takes about 3 minutes because it reads about 150 Wikipedia pages at 1 request/s.
Later runs read from the cache and take seconds.

### Sources (public data only)

| Source | What | Access | Licence |
|---|---|---|---|
| [Wikidata](https://www.wikidata.org) | humans with an occupation under *visual artist* (Q3391743), born 1960 or later: label, aliases, description, birth/death year, birthplace, citizenship (+ demonym), occupations, movement (P135), represented by (P1875), exhibition history (P608), member of (P463), student of (P1066), website (P856), ULAN id (P245), sitelinks | SPARQL on the [QLever](https://qlever.dev) mirror, `https://qlever.dev/api/wikidata` | CC0 |
| [Wikipedia](https://www.wikipedia.org) (en, it) | lead paragraphs of the article of shortlisted artists (theme, date checks), quoted briefly with a link | `https://<lang>.wikipedia.org/wiki/<title>`; robots.txt allows `/wiki/` and disallows `/w/api.php` and `/api/`, so the API is not used | CC BY-SA 4.0 |
| [Getty ULAN](https://www.getty.edu/research/tools/vocabularies/ulan/) | names and variants, birth/death year, birthplace, nationality, roles, professional relations (collaborated with, member/founder of, student/teacher of) | one Linked Art JSON record per id, `https://vocab.getty.edu/ulan/<id>.json` | [ODC-By 1.0](https://opendatacommons.org/licenses/by/1-0/): credit "Getty Union List of Artist Names®" |

**Why QLever and not `query.wikidata.org`:** `query.wikidata.org/robots.txt` disallows `/sparql`,
and `www.wikidata.org/robots.txt` disallows `/w/api.php`, so the tool does not call them. QLever (University of
Freiburg) serves an up-to-date copy of Wikidata, and its robots.txt does not exclude the API. The Getty SPARQL
endpoint has been retired; `vocab.getty.edu` has no robots.txt exclusions.

**Politeness:** `agent/opendata/http.py` checks robots.txt (fetched with the tool's own User-Agent; if
robots.txt cannot be reached, the host is refused). It waits at least 1 s between requests to a host, retries 429/5xx
with exponential backoff (honouring `Retry-After`) and caches every response under `data/cache/`, so a re-run
does not hit the sources again.

**What is not kept:** ULAN family relations (parent, sibling, spouse; codes 15xx) and sex/gender are dropped
when the record is parsed. No contact details are collected beyond an official website listed on Wikidata. No
health data is collected. Downloaded data, derived files and outputs live in `data/`, which is git-ignored.
The repo contains only code, a fictional test fixture, an *example* profile and aggregate metrics.

### Pipeline

| Step | Module | Output |
|---|---|---|
| collect | `wikidata.py`, `ulan.py`, `fetch.py` | `data/raw/wikidata_artists.jsonl`, `data/raw/ulan_records.jsonl` |
| identity resolution | `matching.py` | `data/derived/matches.json` (pair, score, reasons) |
| enrichment | `merge.py` | `data/derived/artists_merged.jsonl`: one profile per artist, fields from all sources, birth/death conflicts flagged |
| graph | `network.py` (networkx) | `data/out/graph.graphml` (Gephi, Cytoscape), `data/out/graph.json` (node-link), `graph_summary.json` |
| affinity | `affinity.py` | score in [0, 1], per-component values and readable reasons |
| review queue | `review.py` | `data/out/review_queue.json`, schema in `agent/opendata/review_queue.schema.json` |

**Identity resolution.** Names are normalised: accents, punctuation and qualifiers in parentheses are removed, and
"Surname, Given" is turned around. Blocking keeps pairs that share a first or last name token and reach a name
similarity of at least 0.6. Each pair gets 12 features: best name similarity over all variants, exact
variant/preferred-name match, birth year equal / ±1 / conflicting / missing, conflicting death year,
nationality match or conflict, same birthplace, and role overlap. A logistic regression with class balancing
scores the pairs, and a greedy one-to-one assignment keeps the pairs above a threshold. Each match records its
reasons ("same name", "same birth year", "different nationality"…). In production a shared external id (Wikidata P245 = ULAN id) links
two records outright; the evaluation switches this off, because P245 is the gold.

**Graph.** Node types: `artist`, `gallery`, `exhibition`, `movement`, `group`, `person`. Edge kinds:
`represented_by`, `exhibited_at`, `movement`, `member_of`, `student_of`, `teacher_of`,
`collaborated_with`, `influenced`. There is also a derived `co_exhibited` edge between artists who appear
in the same exhibition. A relation that points to another known artist, through any of that artist's source
ids, becomes an artist–artist edge. Artists with no relation are left out of the export.

**Affinity profile.** The profile is a JSON file. [`profiles/example.json`](profiles/example.json) is
illustrative. The real Bohème profile should be saved as `profiles/<name>.local.json` (git-ignored) and passed with
`--profile`. The score is the weighted mean of `media` (roles, or the description at a lower weight), `place`
(citizenship, nationality, birthplace, description), `generation` (birth-year range with a linear fade outside it) and
`network` (a gallery, exhibition or group whose name matches profile keywords). Deceased artists are excluded. Every
contributing component adds one reason, for example `works in photography (role: photographer)`,
`citizenship: Italy (Italy)`, `born 1986, within the profile's generation`, `represented by …`.

**Review queue (schema 1.0).** The schema is stable: fields may be added, but never renamed or removed. Each item has
`id` (`wikidata:Q…` / `ulan:…`), `name`, `sources` (`[{source, id, url}]`), `score`, `reasons`, `status`
(`pending` · `approved` · `rejected` · `on_hold`), plus `components`, `popularity` and `details` (birth year,
countries, occupations, website, match score and reasons, conflicts). Items are sorted by score, then by popularity.
The file is ready to import into Notion or the admin.

### Evaluation (held-out data, against baselines)

Run on 2026-12-11. The data are 158,576 Wikidata artists and 1,999 ULAN records. The ULAN records are a deterministic hash sample
of the 6,235 ULAN ids that Wikidata links to; one id returned 404. There are also 595 ULAN-only distractors. The committed
reports contain aggregate numbers only:
[`match_results.json`](eval/opendata/match_results.json) (with distractors),
[`match_results_pool_only.json`](eval/opendata/match_results_pool_only.json),
[`affinity_results.json`](eval/opendata/affinity_results.json) and
[`theme_results.json`](eval/opendata/theme_results.json).

**1. Identity resolution. Gold: the real Wikidata→ULAN links (P245).** ULAN records are split 50/50 by a hash of their
id. The logistic weights and the threshold are fitted on **dev only**. The numbers below come from **test**: 1,023 gold links,
matched against all 158,576 Wikidata records, with P245 hidden from the matcher.

*Distractors* make precision harder to earn. These are ULAN records that are **not** any in-scope artist (595, of which 273 are in test):
- people who share the exact name of a pool artist, or only the surname;
- people linked to *other*, out-of-scope Wikidata items, so they are known to be different people;
- people a pool artist is professionally related to in ULAN.

Any link to a distractor is a false positive. `python -m agent.opendata fetch-distractors` downloads them.

| System (test split) | Pool only: P / R / F1 | **With distractors**: P / R / F1 (95% CI) | FP on distractors |
|---|---|---|---|
| Baseline: same normalised name | 0.976 / 0.942 / 0.959 | 0.957 / 0.942 / 0.950 (0.939–0.960) | 19 |
| Learned, name features only (ablation) | 0.991 / 0.979 / 0.985 | 0.976 / 0.979 / 0.978 (0.970–0.984) | 17 |
| **Learned, all features** | **0.995 / 0.993 / 0.994** | **0.983 / 0.982 / 0.983 (0.977–0.989)** | **13** |

With distractors, the full matcher makes 35 errors against the baseline's 102 (17 FP + 18 FN vs 43 FP + 59 FN). Blocking
recall is 0.999. The remaining false positives are mostly namesakes with no birth year in ULAN, where the name is all there is to go on.

**2. Affinity vs popularity (cross-source proxy, declared method).** For each brief, the scorer sees only the Wikidata
record of the 1,023 test-split artists. The label comes from the independent Getty ULAN record of the same person: ULAN
must place the artist in the brief's disciplines, place and age. The scorer is configured by hand and never fitted on these labels. Two
settings are reported:
- the example profile (29 positives);
- six briefs **declared in code before running** (`PROXY_BRIEFS` in `eval_affinity.py`: photography/video in Italy or
  Europe, painting in Europe, sculpture/installation internationally, a photography award under 40, performance/new media in Italy, and
  illustration in Europe), with **313 positives** in total. One brief has no positive and is left out of the macro mean.

| Ranking | Example profile: AUC / AP / P@50 | 6 briefs, macro: AUC / AP / P@50 |
|---|---|---|
| Random (mean of 20) | 0.490 / 0.031 / 0.024 | 0.497 / 0.066 / 0.062 |
| Baseline: popularity (sitelinks) | 0.322 / 0.021 / 0.000 | 0.443 / 0.058 / 0.012 |
| **Affinity** | **0.982 / 0.686 / 0.500** | **0.923 / 0.710 / 0.444** |

This checks that discipline, place and age are read correctly from noisy data. It does not measure editorial taste. That requires
`reference_artists` (editors' past picks) in a local profile; `eval-affinity` then reports them with the same metrics and baselines.

**3. Theme (embeddings) vs keywords (held-out labels: Wikidata genre P136).** The method is in `eval_theme.py` and was fixed before running.
- *Population:* 284 in-scope artists with an English Wikipedia article and one of 9 visual-art genres (portrait, public art,
  landscape painting, figurative art, installation art, abstract art, documentary film, performance art, comic).
- *Brief:* for each genre, the brief is "label: Wikidata description".
- *Input and labels:* the scorers see only the Wikipedia lead. The genre statement is the label.
- *Metric:* the macro mean over the 9 genres.

| Theme ranking | macro AUC | AP | P@10 |
|---|---|---|---|
| Random | 0.487 | 0.124 | 0.089 |
| Popularity | 0.572 | 0.157 | 0.122 |
| Baseline: keywords (the method used before embeddings) | 0.772 | **0.403** | 0.422 |
| Embeddings alone (`nomic-embed-text`, best sentence) | 0.770 | 0.357 | **0.489** |
| **Keywords + embeddings (what `opencall` uses)** | **0.807** | 0.393 | 0.456 |

The combination beats the keyword baseline on AUC in 7 of 9 genres. The gain is real but modest (+0.035 AUC). Embeddings alone
put more true positives in the top 10. Keywords are a strong baseline here because genre names often appear verbatim in the
text. The embeddings matter for themes that are *described* rather than named, as in the example brief ("periferie urbane",
"paesaggi di confine").

Re-run everything:

```sh
python -m agent.opendata fetch                   # 2,000 ULAN records (~1.5 h the first time, cached afterwards)
python -m agent.opendata fetch-distractors       # 600 ULAN-only distractors (~25 min)
python -m agent.opendata eval-match --no-distractors --out eval/opendata/match_results_pool_only.json
python -m agent.opendata eval-match              # with distractors; also fits the model used by `match`
python -m agent.opendata eval-affinity
python -m agent.opendata eval-theme              # needs Ollama with nomic-embed-text; ~5 min the first time
python -m agent.opendata all                     # matches, graph, review queue in data/out/
```

On this data, `all` produces a graph with 13,732 nodes and 11,871 edges: 8,942 artists with at least one relation,
314 galleries, 251 exhibitions, 246 movements and 2,893 groups.

### Limits of this step

- ULAN has no public search any more, so namesake distractors come through Wikidata (ULAN people linked to other
  items) and through ULAN relations. People that neither covers are still missing.
- Wikidata's scope ("visual artist" subclasses) also covers film directors and comics artists. Discipline filters remove them
  from an open call when the brief names disciplines.
- Few young artists have a Wikipedia article: in the example call, 32 of 36 eligible candidates have no long text, so their theme
  is marked "not assessable". Artists' own websites (the browser agent) are the natural next source of text.
- Wikidata has few gallery and exhibition links for living artists (P1875: 2,150, P608: 285), so the graph is sparse.
- All affinity checks are proxies until editors provide reference picks. "Fit" is not artistic merit: an editor decides.

## Ethics and limits

## Limiti

The queue is a starting point, not a selection: verify sources before contacting anyone. Public data
may not cover requirements such as Italian residence for foreign applicants or exact birth dates.
Theme matching is limited when candidates lack extended text; in the documented run, 25 of 27 had
no Wikipedia article and their theme could not be assessed. See [the real-world trial](docs/PROVA.md).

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
agent/opendata/   python -m agent.opendata: http (robots, pacing, cache) · wikidata · ulan · wikitext · matching · merge ·
                  network · affinity · brief · opencall · datecheck · embeddings · review (+ schema) ·
                  eval_match · eval_affinity · eval_theme · cli
briefs/           example_open_call.md (fictional, realistic open-call brief); gfi_2027_reti_networks.md (real public call, summarised, with link)
profiles/         example.json (illustrative editorial profile; real ones are *.local.json, git-ignored)
eval/opendata/    match_results(_pool_only).json · affinity_results.json · theme_results.json (aggregate metrics only)
data/             downloads, cache, derived files and outputs (git-ignored; python -m agent.opendata fetch re-creates it)
eval/             tasks.json (goals + expected artists) · run_eval.py (compat wrapper)
bench/            python -m bench: runner.py · chart.py · results.json · results_before.json
docs/             benchmark.png
.github/          CI: ruff, mypy, pytest + coverage, offline benchmark smoke run
tests/sites/      fictional fixture sites (web/ and instagram/)
```

## License

MIT, see [LICENSE](LICENSE). Copyright (c) 2026 Simone Carducci.
