<p align="center">
  <img src="assets/neti.png" width="120" alt="Neti logo">
</p>

<h1 align="center">Neti</h1>

<p align="center">
  A local-first, offensive-security intelligence collector with AI-assisted discovery and a dual-mode interface.
</p>

<p align="center">
  <a href="../../actions/workflows/build-exe.yml"><img src="../../actions/workflows/build-exe.yml/badge.svg" alt="Build Neti.exe"></a>
  <img src="https://img.shields.io/badge/python-3.10%2B-3776AB" alt="Python 3.10+">
  <img src="https://img.shields.io/badge/platform-Windows%20%7C%20Linux%20%7C%20macOS-lightgrey" alt="Platforms">
  <a href="LICENSE"><img src="https://img.shields.io/badge/license-MIT-green" alt="MIT License"></a>
</p>

---

**Neti** gathers offensive-security signal from GitHub, security blogs, feedless researcher sites, CVE feeds, optional X/Twitter accounts and AI-assisted web search. It deduplicates, filters, tags, scores and validates every candidate, stores what survives in SQLite, and serves the result through a fast single-page UI with two complete looks: **Hacker** (default) and **Vedanta**.

The name comes from *neti neti* — "not this, not this" — the practice of discarding what a thing is not until only the signal remains. That is also what the filter pipeline does.

Everything runs locally: Python and FastAPI on the back end, vanilla HTML/CSS/JS on the front end, SQLite for storage, no Node build step, no cloud account and no telemetry.

## Highlights

- **Six pluggable collectors** — GitHub, RSS/Atom, web-index crawling, CVE feeds, AI web search and optional X/Twitter.
- **AI discovery** — rotating search queries, a daily LLM query planner, source-watch queries for researchers you follow, and listing-page expansion that finds new posts even when a search engine has only indexed the blog index.
- **Optional AI triage** — an OpenAI-compatible LLM can keep/drop candidates, assign relevance, tags and summaries. Without a key, keyword filtering still works.
- **Aggressive noise removal** — explainable keyword scoring, quality exclusions and live URL validation; only reachable, relevant items are stored.
- **Two full personalities** — instant toggle between a red monochrome **Hacker** theme and a gold serif **Vedanta** theme, each with its own vocabulary, palette, icons and artwork.
- **Extensible plugin system** — drop a folder under `plugins/` to add collectors, filters, themes or output sinks.
- **Single-file Windows app** — the prebuilt `Neti.exe` opens a native window, starts a background sweep and manages autostart and a desktop shortcut.

---

## Quick start

### Windows (prebuilt executable)

Download or open `Neti.exe` — no installation is required. On first launch it creates editable `config/` and `plugins/` folders next to the executable, opens a native desktop window, and starts a background collection sweep. If WebView2 is unavailable it falls back to your default browser.

```powershell
.\Neti.exe                # native window + startup sweep
.\Neti.exe --browser      # default browser instead
.\Neti.exe --collect      # run one sweep and exit
.\Neti.exe --no-browser   # headless API/UI server only
.\Neti.exe --version
```

Other launcher flags: `--window`, `--auto-collect`, `--quiet`, `--host`, `--port`, `--install-autostart`, `--remove-autostart`.

### From source (Windows, Linux, macOS)

Requirements: Python 3.10+ (3.12 recommended) and pip.

```bash
# Linux / macOS
./run.sh                   # creates .venv, installs deps, serves http://127.0.0.1:8787
./run.sh collect           # one collection cycle
```

```powershell
# Windows PowerShell
.\run.ps1
.\run.ps1 collect
```

Or manually:

```bash
python -m venv .venv
source .venv/bin/activate        # Windows: .venv\Scripts\activate
pip install -r requirements.txt
uvicorn web.server:app --host 127.0.0.1 --port 8787
python scripts/collect.py        # optional first sweep
```

Open `http://127.0.0.1:8787`. The database starts empty; press **RE-SWEEP** in the UI or run the collect command to populate it. Interactive API docs are served at `/docs`.

---

## API keys and tokens

Neti works with **no tokens at all** — GitHub search, RSS, web-index crawling and CVE feeds run keyless. Tokens remove rate limits and unlock the AI layer. Keys can be entered in the in-app **AI Settings** modal (stored locally in `data/ai.json`, git-ignored) or provided through environment variables. Nothing secret is ever committed.

Resolution order for AI settings:

```
data/ai.json (Settings UI)  >  environment variables  >  config/sources.yaml
```

The settings API is write-only for secrets: it returns a masked hint and whether a key is set, never the raw key.

| Credential | What it unlocks | Environment variables |
|---|---|---|
| **LLM API key** | AI triage filter, daily query planner | `NETI_LLM_API_KEY`, `TOKENROUTER_API_KEY`, `DEEPSEEK_API_KEY`, `OPENAI_API_KEY` |
| **LLM endpoint / model** | Any OpenAI-compatible `/chat/completions` API (OpenAI, OpenRouter, DeepSeek, local vLLM/Ollama, …) | `NETI_LLM_BASE_URL`, `NETI_LLM_MODEL` |
| **Search API key** | AI web-search discovery | `NETI_SEARCH_API_KEY` or provider-specific below |
| **Search provider** | `langsearch` (default), `tavily`, `brave`, `serper`, `exa`, `generic` | `NETI_SEARCH_PROVIDER`, `NETI_SEARCH_BASE_URL`, `LANGSEARCH_API_KEY`, `TAVILY_API_KEY`, `BRAVE_API_KEY`, `SERPER_API_KEY`, `EXA_API_KEY` |
| **GitHub PAT** | Higher search limits, reliable GitHub Security Advisories, optional code search | `GITHUB_TOKEN` |
| **X / Twitter** | Optional `x_twitter` collector (disabled by default) | `X_BEARER_TOKEN`, `X_RSSHUB_BASE` |
| **Server / paths** | Bind address, alternate directories | `NETI_HOST`, `NETI_PORT`, `NETI_CONFIG_DIR`, `NETI_DATA_DIR`, `NETI_PLUGINS_DIR`, `NETI_DESKTOP_DIR` |

- **Default LLM:** TokenRouter (`https://api.tokenrouter.com/v1`) with `deepseek/deepseek-v4.1-flash-1214-free`. For a local model, set the base URL to e.g. `http://localhost:11434/v1` (and `allow_keyless: true` if it needs no key).
- **Default search:** LangSearch. Neti sends `freshness: noLimit` by default because LangSearch's server-side freshness filter can drop pages without a `datePublished` field; recency is enforced locally instead.
- **422/quota handling:** 429 responses that mention quota, balance or credit are treated as a non-retryable quota stall. Other transient errors retry with backoff.
- **Failure alerts:** expired, revoked, exhausted or unreachable credentials are classified (`auth`, `quota`, `rate_limit`, `network`, `server`, `config`, `error`) and shown as a banner, a dot on the Settings gear and a list inside the modal. A successful call or changing the credential clears the alert.
- **Model discovery:** the Settings modal can query `<base_url>/models` to populate the model list.

See `.env.example` for a documented template of every variable, and `config/sources.yaml → ai` for endpoints, timeouts and retry defaults.

---

## What gets collected

| Collector | Badge | Default | What it does |
|---|---|---|---|
| `github_search` | `GIT` | on | Runs configurable `pushed:` query templates, splits large time windows, mines seed-repo READMEs for repositories and domains, follows candidate repos and optionally searches code. |
| `rss_feed` | `BLOG` | on | Fetches configured RSS/Atom feeds, probes known and candidate domains for feeds, expands article references into a bounded candidate pool and extracts author/date/summary. |
| `web_index` | `BLOG` | on | Covers researchers who publish on feedless sites. Crawls explicit seed pages, listing pages, `robots.txt` and sitemaps; parses OpenGraph, meta, JSON-LD and `<time>` metadata; follows same-site `hreflang` alternates to the preferred language; caches parsed articles. |
| `cve_feed` | `CVE` | on | Filters the NVD 2.0 recent feed to CISA KEV entries or explicit exploitation signals, plus Exploit-DB RSS and GitHub Security Advisories. |
| `ai_search` | by URL | on (no-op without a search key) | Provider-agnostic web-search discovery with source-watch queries, a daily LLM planner, a rotating query bank and listing-page expansion. |
| `x_twitter` | `X` | **off** | Optional official X API v2, RSSHub or best-effort public syndication. Enable in `config/plugins.yaml`. |

---

## AI discovery

`ai_search` is what makes fresh, low-volume sources show up quickly. Each sweep it builds a bounded query list and runs it through the configured search provider:

1. **Source-watch queries** derived automatically from `web_index.seeds` (for example `EchoBlancos tradecraft`, `EchoBlancos research`), rotated two per run. Search engines often rank a brand's listing page above a brand-new article, so asking for the brand surfaces the listing.
2. **Daily LLM query planner** asks the configured model for fresh angles for today, cached per day in `data/cache/ai_query_plan.json`.
3. **Custom queries** from `ai_discovery.queries` or Settings can replace the rotation when you want exact control (placeholders `{YEAR}`, `{MONTH}`, `{DATE}`, `{TODAY}`).
4. **Rotating built-in bank** of 38 offensive-security angles fills the remaining budget.

**Listing expansion** closes the search-index-lag gap. When a search hit is a listing or homepage (`/`, `/blog`, `/research`, `/tradecraft`, `/writeups`, …), Neti fetches it, parses its fresh article links and emits the articles instead of the listing. If an article has a same-site `hreflang` alternate for `prefer_lang` (default `en`), the alternate is fetched and its title, description and language are used, so a Turkish default page with an `/en` alternate arrives in English with the `/en` URL. Expanded items are placed ahead of plain hits and capped by `max_candidates`.

Domains surfaced by search are added to the shared candidate pool so `web_index` and `rss_feed` can keep watching them. Discovery is bounded by `max_queries_per_run`, `results_per_query`, `max_candidates`, listing/link caps and per-URL caches; everything is configurable from **Settings → Discovery** or `config/sources.yaml → ai_discovery`.

**AI triage** (`plugins/filters/ai_triage`) is a separate, optional use of the LLM: it batches candidates, produces `keep`/drop, relevance 0–10, controlled tags, a summary and a one-line rationale, and caches verdicts per URL. Without an LLM key it passes items through untouched and the keyword filters remain the fallback.

---

## How it works

```
collect → dedupe → filter → tag → score → validate URLs → store → report → export
```

1. **Collect** — enabled collectors run concurrently in a thread pool; one failing source never breaks a sweep. Its error is recorded in the run report and source health.
2. **Dedupe** — URL normalization strips fragments, tracking parameters and `www.`; duplicates merge their `sources` and `origins`.
3. **Filter** — in order: `ai_triage` (optional), `keyword_matrix` (required offensive keyword unless AI keeps the item), `noise_excluder` (low-signal terms, off-topic/defensive content, awesome-lists, stale/forked/low-star repos, pure CTF write-ups, vendor marketing, non-English content without a PoC) and `topic_tagger`.
4. **Score** — high-weight keywords (+2, capped at 10), normal keywords (+1), low-weight terms (−2), GitHub stars (+2/+4 tiers), freshness (+2 within 48 h) and a code/PoC link (+1). The threshold defaults to 4; below-threshold items are dimmed in the UI, not hidden. Every item keeps its score breakdown.
5. **Validate** — survived items are checked with a parallel HEAD request (GET fallback on bot-blocking statuses); unreachable URLs are dropped.
6. **Store and report** — items are upserted by normalized URL; items excluded by current filters are removed on the next sweep, so tuning filters also cleans old noise. Each sweep writes a JSON report, updates source health and invokes output plugins (`json_export` writes `data/exports/`).

Topics are a controlled vocabulary of 18 tags: `maldev`, `evasion`, `c2`, `privesc`, `redteam`, `exploitdev`, `initial-access`, `persistence`, `lateral-movement`, `credential-access`, `opsec`, `edr-bypass`, `shellcode`, `injection`, `syscalls`, `amsi`, `etw`, `ad-attack`.

---

## Interface

- **Header** — stats, source health chips, date window (`24H / 7D / 30D / ALL`), search, **RE-SWEEP**, last sweep and the **VEDANTA | HACKER** switch.
- **Feed rows** — source badge, priority score, AI badge and rationale, title, matched keywords/topics, metadata, date, archive link, save and share buttons. Watchlist hits pin to the top.
- **Detail drawer** — summary, raw description, metadata, score breakdown, matched terms, AI rationale and actions.
- **Watchlist** — global terms and exact topic locks; hits are counted and pinned.
- **Saved** — full snapshots stored in SQLite that survive sweeps, filter changes and retention.
- **AI Settings modal** — configure LLM and search providers, fetch models, test connections, see credential/quota alerts and tune discovery without editing files.
- **Search** — server-side across title, summary, description, author, domain, URL, language, keywords and topics. All words must match in any order; `echo blancos` also matches `echoblancos`.
- **Keyboard** — `R` refresh, `/` search, `W` watchlist, `A` archive, `V` toggle theme, `S` save, `Esc` close.

### Themes and registers

| Register | Theme | Palette | Typography | Motif |
|---|---|---|---|---|
| `hacker` (default) | `rudra` | near-black, red `#ff2d2d` | JetBrains Mono | scanlines over red ritual candles |
| `vedanta` | `advaita` | near-black, gold `#d4a24c` | Cormorant Garamond + Candara | bindu |

Both registers carry an identical 128-key label set; the UI swaps labels, palette, brand mark, favicon and artwork instantly. Parity is enforced by the smoke test.

### Launch behavior

Every GUI launch shows a short full-screen launch banner in the current register (Hacker: *"The hunt begins..."*; Vedanta: *"Rest in ekagrata; let the signals arise and pass."*), dismissed by any input or after three seconds of inactivity. It is tied to the server launch ID so it appears on each app start and on login, but not on a page reload within the same run.

On Windows, the first GUI launch seeds `config/` and `plugins/` beside the executable, creates `data/`, registers login autorun (`Neti.exe --window --auto-collect`) and adds a Desktop shortcut. Both defaults are remembered if you turn them off. Headless runs never touch the registry or Desktop. Every GUI launch opens the UI and starts a background collection sweep immediately; closing the window during a sweep exits immediately and the interrupted run is marked failed and cleaned up later.

---

## Configuration

All configuration lives in `config/` and is re-read per request or sweep. Restart after adding a plugin.

| File | Purpose |
|---|---|
| `config/sources.yaml` | Server settings, GitHub/RSS/web-index/X/CVE source configuration, AI endpoints and `ai_discovery` tuning. |
| `config/filters.yaml` | Keyword matrix, exclusion rules, scoring weights, URL validation and topic tag rules. |
| `config/vocab.yaml` | Both 128-key label registers, fixed labels, topic vocabulary, default register and theme mapping. |
| `config/plugins.yaml` | Enable/disable plugins and deep-merge per-plugin config overrides over `sources.yaml` / `filters.yaml`. |

Useful knobs:

- **Add an RSS feed** — append `{name, url}` to `rss.feeds` in `config/sources.yaml`.
- **Add a feedless blog** — append a seed to `web_index.seeds`; the same seed automatically becomes a rotating watch query in `ai_search`:
  ```yaml
  - name: "Researcher (posts)"
    url: "https://example.com/posts"
    # sitemap: "https://example.com/sitemap.xml"
    # include: ["^/posts/"]
    # probe_sitemap: true
  ```
- **Tune strictness** — edit keyword weights, exclusions or `scoring.threshold` in `config/filters.yaml`, run a sweep and inspect `excluded_samples` in the latest report under `data/reports/`.
- **Widen discovery** — raise `ai_discovery.max_queries_per_run`, `results_per_query`, `max_candidates`, `max_age_days` or add custom queries, either in `config/sources.yaml` or Settings → Discovery.
- **Change UI wording** — edit both registers in `config/vocab.yaml`; keys must stay identical.

`${ENV}` placeholders in YAML strings expand from the environment (missing variables become empty strings).

---

## HTTP API

The FastAPI backend exposes JSON endpoints under `/api/`; interactive documentation is at `/docs`.

| Method | Path | Purpose |
|---|---|---|
| `GET` | `/api/health` | Liveness check (`{ok, time}`). |
| `GET` | `/api/bootstrap` | Vocab registers, themes, source definitions, saved count, prefs, launch ID and AI status for the UI. |
| `GET` | `/api/items` | Feed query: `source`, `topic`, `range` (`24h\|7d\|30d\|all`), `q` (multi-word AND), `limit`, `offset`; returns enriched items, watchlist hits and filter state. |
| `GET` | `/api/stats` | Totals by source/topic, latest run and report summary. |
| `GET` | `/api/sources/health` | Per-collector state (`ok`, `degraded`, `down`, `disabled`, `pending`), errors and warnings. |
| `POST` | `/api/refresh` | Start a background sweep; returns immediately. |
| `GET` | `/api/refresh/status` | Whether a sweep is running and the latest run summary. |
| `GET` / `POST` / `DELETE` | `/api/watchlist[/{id}]` | List, add (`{kind: "global"\|"topic", value}`) or remove watch entries. |
| `GET` / `POST` / `DELETE` | `/api/saved[/{saved_id}]` | List, snapshot (`{item_id}`) or remove saved items. |
| `GET` / `POST` | `/api/prefs` | Read or set the selected register (`DELETE` resets to default). |
| `GET` / `POST` | `/api/autostart` | Read or toggle Windows login autostart (`{enabled}`). |
| `GET` / `POST` / `DELETE` | `/api/ai/settings` | Read redacted AI settings + health; save LLM/search/discovery config; delete local keys and reset. |
| `GET` | `/api/ai/status` | Current AI health snapshot and readiness flags. |
| `POST` | `/api/ai/models` | List models from the configured LLM endpoint. |
| `POST` | `/api/ai/test` | Live-test the LLM or search configuration (`{section: "llm"\|"search", config?}`). |

`POST /api/ai/settings` accepts `{llm?, search?, discovery?}`. A non-empty `api_key` replaces the stored key, an omitted/empty key keeps it, and `clear_key: true` removes it. Discovery values are validated and clamped; credential or endpoint changes clear stale health alerts. Raw keys are never returned, logged or written to health files.

---

## Extending Neti

Plugins live in `plugins/<type>/<name>/` with a `manifest.yaml` and `plugin.py`, and are discovered at startup. A broken plugin is recorded in the registry errors and never takes the app down. Add a folder and restart.

```yaml
name: my_plugin
type: collector        # collector | filter | theme | output
enabled: true
class: MyCollector
description: What this plugin does
config_section: my_plugin   # base config section in sources.yaml or filters.yaml
order: 20                   # filters only; lower runs first
source: BLOG                # collectors only
label: My Source            # collectors only
```

Base classes live in `core/registry.py`:

- `CollectorPlugin.fetch(config, since) -> list[Item]`
- `FilterPlugin.apply(items, config) -> list[Item]` — mark rejects with `item.mark_excluded(reason, self.name)`
- `ThemePlugin.css_vars() -> dict` / `templates() -> dict`
- `OutputPlugin.export(report, items, config) -> None`

Built-in plugins:

| Type | Plugins |
|---|---|
| Collectors | `github_search`, `rss_feed`, `web_index`, `cve_feed`, `ai_search`, `x_twitter` |
| Filters | `ai_triage` (order 5), `keyword_matrix` (10), `noise_excluder` (20), `topic_tagger` (30) |
| Themes | `advaita`, `rudra` |
| Outputs | `json_export` |

Other extension points:

- **New search provider** — subclass `SearchProvider` in `core/ai_search.py`, decorate with `@register_provider`, and implement `search(...)`. It becomes available in config, environment and the Settings UI automatically.
- **New LLM endpoint** — no code required; use any OpenAI-compatible `/chat/completions` and `/models` endpoint.
- **New theme** — implement `css_vars()` and add a register mapping in `config/vocab.yaml`.
- **New output** — implement `export()` for webhooks, Markdown, chat notifications or automation pipelines.

A minimal collector:

```python
# plugins/collectors/hackernews/plugin.py
from core.models import Item
from core.registry import CollectorPlugin


class HackerNewsCollector(CollectorPlugin):
    name = "hackernews"
    source = "BLOG"

    def fetch(self, config, since):
        base = config.get("url", "https://hacker-news.firebaseio.com/v0")
        # fetch and return Item(...) objects
        return []
```

Enable it in `config/plugins.yaml` (or rely on its manifest default) and add its base config under `hackernews:` in `config/sources.yaml`.

---

## Project structure

```
.
├── Neti.exe                 # prebuilt Windows x64 executable
├── neti.py                  # launcher: GUI/browser/headless, --collect, autostart
├── neti.spec                # PyInstaller one-file spec
├── build.ps1 / build.sh     # build dist/Neti.exe or dist/Neti
├── run.ps1 / run.sh         # create venv, install deps, run or collect
├── Makefile                 # setup / run / collect / test / build shortcuts
├── requirements*.txt        # runtime and build dependencies
├── .env.example / .gitignore
├── assets/                  # source artwork, generated icons and backdrops
├── config/                  # sources, filters, vocab, plugins
├── core/                    # config, models, registry, pipeline, db, AI layer, prefs, logging
├── plugins/
│   ├── collectors/          # github_search, rss_feed, web_index, cve_feed, ai_search, x_twitter
│   ├── filters/             # ai_triage, keyword_matrix, noise_excluder, topic_tagger
│   ├── themes/              # advaita, rudra
│   └── outputs/             # json_export
├── scripts/                 # collect.py, smoke tests, icon generator, systemd/cron files
├── web/                     # FastAPI server, single-page UI, styles, icons, backdrop
└── .github/workflows/       # CI: build and smoke-test Neti.exe, attach to releases
```

`FILES.md` contains a per-file inventory.

---

## Development

### Runtime data

Runtime state lives in `data/` next to the executable or project root (override with `NETI_DATA_DIR`) and is excluded from version control:

- `neti.db` — SQLite WAL database (`items`, `watchlist`, `saved`, `source_health`, `runs`, `meta`)
- `ai.json` — local AI settings and keys (write-only via the API)
- `ai_health.json` — last AI health per section, no secrets
- `prefs.json`, `autostart.json`, `desktop_shortcut.json`
- `reports/run-*.json`, `exports/latest_*.json`, `logs/collector.log`
- `cache/` — candidates, feed probes, article metadata, AI triage verdicts, query plan and search history

Back up `neti.db` (and `ai.json` if you want to keep keys) to preserve saved items and configuration. Delete `prefs.json` to reset the look, or use **Clear keys** in Settings to remove stored AI credentials.

### Tests

```bash
python scripts/smoke_test.py              # 142 offline contract checks (UI, API, config, AI layer)
python scripts/exe_smoke_test.py Neti.exe # 35 checks against a running built executable
```

The in-process suite runs offline against isolated temp data for mutating tests and covers UI assets, vocabulary parity, item filters and multi-word search, web-index metadata and language alternates, watchlist/saved/prefs, autostart and desktop-shortcut behavior, the entire AI layer (settings, health classification, retry/quota handling, search adapters, triage, query planner, source-watch queries, listing expansion) and the AI endpoints. The executable suite boots the binary headless in a throwaway directory and cleans up after itself.

### Build

```powershell
# Windows
.\build.ps1 -Clean        # -> dist\Neti.exe, windowed single-file build
```

```bash
# Linux / macOS (produces dist/Neti)
./build.sh --clean
```

Dependencies are split between `requirements.txt` (runtime) and `requirements-build.txt` (PyInstaller, Pillow). The spec bundles `web/`, `config/`, `plugins/`, the app icon and the required hidden imports. After rebuilding, run `scripts/exe_smoke_test.py` against the new binary and copy `dist\Neti.exe` to `Neti.exe` at the repository root if you ship the prebuilt copy.

The GitHub Actions workflow `.github/workflows/build-exe.yml` builds and smoke-tests `Neti.exe` on `windows-latest` for pushes and pull requests, uploads it as an artifact, and attaches it to GitHub Releases for `v*` tags.

### Regenerating artwork

Edit `assets/hacker-source.png` or `assets/vedanta-source.jpg` and run:

```bash
python scripts/make_icons.py    # requires Pillow
```

This regenerates the themed icons, favicons and backdrops used by the app, asset folders and PyInstaller spec.

### Scheduling

The server is separate from collection, so scheduled sweeps are simple:

- **Linux:** `scripts/neti.service`, `scripts/neti.timer` (every four hours, persistent, jitter) and optional `scripts/neti-web.service`; use an environment file at `/etc/neti.env`.
- **cron:** `scripts/neti.cron` (`17 */4 * * *`), logging to `data/logs/cron.log`.
- **Windows Task Scheduler:** run `Neti.exe --collect --quiet` or `powershell -ExecutionPolicy Bypass -File run.ps1 collect` every four hours.

---

## Limitations and security notes

- **Local-first, no built-in authentication.** The server binds `127.0.0.1:8787` by default. If you expose it beyond localhost, put it behind an authenticated reverse proxy.
- **Secrets stay local.** Keys live in `data/ai.json` or the environment, are never returned by the API and are redacted from health and error messages. `.env`, `data/`, `.venv/`, `build/` and `dist/` are git-ignored.
- **Discovery is bounded by design.** There is no internet-wide crawling; candidates, probes, listings, LLM calls and query counts all have limits and caches. A brand-new blog that is never seeded, never indexed and never linked from anything crawled has no path in — add it to `web_index.seeds` or custom queries for guaranteed coverage.
- **Heuristics and third parties can be wrong.** Filters can misclassify, and search providers, GitHub, NVD and feeds can rate-limit or go down. Neti records warnings and degrades gracefully rather than failing the whole sweep.
- **Windows executable is Windows-only.** Build on Linux or macOS with `build.sh` for other platforms.
- **License:** released under the [MIT License](LICENSE).

## Roadmap

Ideas that would fit naturally next:

- Notification output plugin (Telegram, Discord, Slack, email digest) for watchlist hits and high-scoring items.
- Webhook, Markdown or Obsidian export sinks with per-item deduplication.
- Deriving source-watch queries from candidate-pool domains, not just explicit web-index seeds.
- Search-provider fallback chains and additional adapters.
- Optional translation for non-English posts without a preferred-language alternate.
- Built-in scheduler and tray icon for the Windows app.
- Richer search operators (quoted phrases, exclusion, date/topic operators) and a stats/trends view.
- Optional API token or basic auth for safe LAN hosting.

## Contributing

Issues and pull requests are welcome. Before opening a PR, run `scripts/smoke_test.py` (and `scripts/exe_smoke_test.py` if you changed packaging or the launcher), keep both vocabulary registers in sync, and update `FILES.md` and this README when you add a plugin or config field.
