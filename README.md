<p align="center">
  <img src="assets/redharvest.png" width="120" alt="RedHarvest logo">
</p>

<h1 align="center">RedHarvest</h1>

<p align="center">
  <b>A local-first, offensive-security intelligence collector<br>with AI-assisted discovery and a clean research interface.</b>
</p>

<p align="center">
  <a href="https://github.com/0xz1nn/RedHarvest/actions/workflows/build-exe.yml"><img src="https://github.com/0xz1nn/RedHarvest/actions/workflows/build-exe.yml/badge.svg" alt="Build RedHarvest.exe"></a>
  <img src="https://img.shields.io/badge/python-3.10%2B-3776AB" alt="Python 3.10+">
  <img src="https://img.shields.io/badge/platform-Windows%20%7C%20Linux%20%7C%20macOS-lightgrey" alt="Platforms">
  <a href="LICENSE"><img src="https://img.shields.io/badge/license-MIT-green" alt="MIT License"></a>
</p>

[![RedHarvest](./assets/RedHarvest.gif)](./assets/RedHarvest.mp4)


---

**RedHarvest** gathers offensive-security and security-research signal from GitHub, security blogs, feedless researcher sites, CVE feeds and AI-assisted web search. It deduplicates, filters, tags, scores and validates every candidate, stores what survives in SQLite, and serves the result through a fast single-page research UI.

Everything runs locally: Python and FastAPI on the back end, vanilla HTML/CSS/JS on the front end, SQLite for storage — no Node build step, no cloud account, no telemetry. Your API keys stay on your machine, the database is a single file, and the UI works with zero configuration.

---

## Index

- [Why RedHarvest?](#why-redharvest)
- [Feature tour](#feature-tour)
  - [Clean, minimal research UI](#clean-minimal-research-ui)
  - [One search box, three modes](#one-search-box-three-modes)
  - [Scan controls](#scan-controls)
  - [Five pluggable collectors — toggle any of them](#five-pluggable-collectors--toggle-any-of-them)
  - [Provider-agnostic AI layer](#provider-agnostic-ai-layer)
  - [Built-in topic keyword management](#built-in-topic-keyword-management)
  - [Explainable noise removal](#explainable-noise-removal)
  - [Two personality registers](#two-personality-registers)
  - [Watchlist and saved snapshots](#watchlist-and-saved-snapshots)
  - [Launch banner and desktop polish](#launch-banner-and-desktop-polish)
- [Quick start](#quick-start)
  - [Windows (prebuilt executable)](#windows-prebuilt-executable)
  - [From source (Windows, Linux, macOS)](#from-source-windows-linux-macos)
- [API keys and tokens](#api-keys-and-tokens)
- [AI discovery](#ai-discovery)
- [How it works](#how-it-works)
- [Interface](#interface)
  - [Themes, registers and color mode](#themes-registers-and-color-mode)
  - [Launch behavior](#launch-behavior)
- [Configuration](#configuration)
- [HTTP API](#http-api)
- [Extending RedHarvest](#extending-redharvest)
- [Project structure](#project-structure)
- [Development](#development)
  - [Runtime data](#runtime-data)
  - [Tests](#tests)
  - [Build](#build)
  - [Regenerating artwork](#regenerating-artwork)
  - [Scheduling](#scheduling)
- [Limitations and security notes](#limitations-and-security-notes)
- [Roadmap](#roadmap)
- [Contributing](#contributing)

---

## Why RedHarvest?

Security research is scattered across GitHub repositories, personal blogs, feedless researcher sites, vulnerability feeds and search engines that index a blog's index page days before the article itself. Reading all of it by hand means checking dozens of sources every day; automating it usually means drowning in keyword noise.

RedHarvest sits in the middle:

- **Collects from five source types at once** — no more tab-hopping between GitHub, RSS, researcher blogs and CVE feeds.
- **Finds things before search engines do** — AI discovery expands blog listing pages, watches the researchers you follow and rotates fresh queries daily.
- **Cuts the noise** — an explainable keyword scoring matrix, quality exclusions, optional LLM triage and live URL validation keep only reachable, relevant signal.
- **Tells you why something is here** — every item carries its matched keywords, topic tags, score breakdown and (optionally) an AI rationale.
- **Stays yours** — local-first, single SQLite file, no account, no telemetry, keys never leave your machine.

---

## Feature tour

### Clean, minimal research UI
A soft, rounded research workspace with a restrained red accent. Light mode by default with an instant dark mode; a compact left rail for filters, topics, sources, date range, watchlist and shortcuts; a compact top-right search cluster; a slim stats strip; and a slide-in detail drawer with score breakdowns, matched terms and actions. No hacker background image, no clutter.

### One search box, three modes
| Mode | What it searches |
|---|---|
| **Feed** | Server-side search of the filtered feed — honors your source toggles, topic chips and date range. Multi-word queries are AND across title, summary, description, author, domain, URL, language, keywords and topics; `echo blancos` also matches `echoblancos`. |
| **All stored** | Unfiltered search across every row ever stored in the database, ignoring source, topic and date range — for "did we ever grab that?" moments. |
| **Live web** | Custom search through the configured search provider, shown as a separate result list. Requires a search key. |

### Scan controls
Start a sweep with **Scan** and abort mid-flight with **Stop scan**. Cancellation is cooperative: collectors and URL validation check the cancellation event and the run is recorded as `cancelled`. Interrupted runs are marked failed and cleaned up later.

### Five pluggable collectors — toggle any of them
Every collector can be switched on or off at runtime from **Settings → Sources & collectors** (persisted in `data/collectors.json`) or via the API; the sidebar has a **Manage** link that jumps straight there. No config file edits needed.

| Collector | Badge | Default | What it does |
|---|---|---|---|
| `github_search` | `GIT` | on | Configurable `pushed:` query templates, large time-window splitting, seed-repo README mining for repositories and domains, candidate-repo following, optional code search. |
| `rss_feed` | `BLOG` | on | Configured RSS/Atom feeds, known/candidate domain feed probing, article reference expansion into a bounded candidate pool, author/date/summary extraction. |
| `web_index` | `BLOG` | on | Researchers who publish on feedless sites: explicit seed pages, listing pages, `robots.txt`, sitemaps, OpenGraph/meta/JSON-LD/`<time>` parsing, same-site `hreflang` alternates to your preferred language, parsed-article caching. |
| `cve_feed` | `CVE` | on | NVD 2.0 recent feed filtered to CISA KEV entries or explicit exploitation signals, plus Exploit-DB RSS and GitHub Security Advisories. |
| `ai_search` | by URL | on (no-op without a key) | Provider-agnostic web-search discovery with source-watch queries, a daily LLM planner, a rotating query bank and listing-page expansion. |

### Provider-agnostic AI layer
- **LLM (optional)** — any OpenAI-compatible `/chat/completions` endpoint. Twelve built-in providers with default endpoint and per-provider env keys: `openai_compatible`, `tokenrouter`, `openrouter`, `deepseek`, `openai`, `groq`, `together`, `fireworks`, `mistral`, `xai`, `gemini`, `ollama`. Switch provider in Settings and the base URL follows; model discovery queries `<base_url>/models`.
- **AI triage (`ai_triage`)** — batches candidates through the LLM for `keep`/drop, relevance 0–10, controlled tags, a summary and a one-line rationale; verdicts are cached per URL. Without a key, items pass through untouched and keyword filters remain the fallback.
- **AI discovery (`ai_search`)** — rotating search queries, a daily LLM query planner, source-watch queries derived from your seeds and listing-page expansion. Works with six search adapters: `langsearch` (default), `tavily`, `brave`, `serper`, `exa`, `generic` JSON.
- **Health & alerts** — credential, quota, rate-limit and network failures are classified, stored without secrets, and surfaced as a banner, a dot on the Settings gear and a list in the modal.

### Built-in topic keyword management
Add custom keywords per topic in **Settings → Topic keywords** (or via `/api/topics/keywords`). Entries are stored in `data/topics.json`, merged into filtering and tagging at scan time, and never rewrite `config/filters.yaml`. Matching items pass the keyword gate and receive the topic tag.

### Explainable noise removal
Every sweep runs `ai_triage` (optional) → `keyword_matrix` → `noise_excluder` → `topic_tagger`. Low-signal terms, off-topic/defensive content, awesome-lists, stale or forked low-star repos, pure CTF write-ups, vendor marketing and non-English content without a PoC are excluded with a recorded reason. Surviving items are scored from high/normal/low-weight keyword hits, GitHub stars, freshness and code/PoC links; every item keeps its breakdown, and below-threshold items are dimmed rather than hidden.

### Two personality registers
| Register | Theme | Palette | Typography |
|---|---|---|---|
| `arson` (default) | `rudra` | red accent `#ff2d2d` | clean sans/mono mix |
| `ardent` | `advaita` | gold `#d4a24c` | serif headings |

Both registers carry an identical 172-key label set and swap labels, accent palette, brand mark and favicon instantly; light/dark is an independent persisted preference. Legacy `hacker` / `vedanta` values in `data/prefs.json` or browser storage map to `arson` / `ardent` automatically.

### Watchlist and saved snapshots
Global substring terms or exact topic locks pin matching items to the top of the feed. **Archive** takes a full SQLite snapshot that survives sweeps, filter changes and retention. Every item also gets an archive.is link and a share button.

### Launch banner and desktop polish
Every GUI launch shows a short full-screen typed banner in the current register (*"The hunt begins…"* / *"Rest in ekāgratā; let the signals arise and pass."*), dismissed by any key, click, or three seconds after typing finishes. On Windows, first launch seeds `config/` and `plugins/` beside the executable, opens a native window, registers login autorun and adds a Desktop shortcut — both remembered if you turn them off.

---

## Quick start

### Windows (prebuilt executable)

Download or open `RedHarvest.exe` — no installation required. On first launch it creates editable `config/` and `plugins/` folders next to the executable, opens a native desktop window, and starts a background collection sweep. If WebView2 is unavailable it falls back to your default browser.

```powershell
.\RedHarvest.exe                # native window + startup sweep
.\RedHarvest.exe --browser      # default browser instead
.\RedHarvest.exe --collect      # run one sweep and exit
.\RedHarvest.exe --no-browser   # headless API/UI server only
.\RedHarvest.exe --version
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

Open `http://127.0.0.1:8787`. The database starts empty; press **Scan** in the UI or run the collect command to populate it. Interactive API docs are served at `/docs`.

---

## API keys and tokens

RedHarvest works with **no tokens at all** — GitHub search, RSS, web-index crawling and CVE feeds run keyless. Tokens remove rate limits and unlock the AI layer. Keys can be entered in the in-app **Settings** modal (stored locally in `data/ai.json`, git-ignored) or provided through environment variables. Nothing secret is ever committed.

Resolution order for AI settings:

```
data/ai.json (Settings UI)  >  environment variables  >  config/sources.yaml
```

The settings API is write-only for secrets: it returns a masked hint and whether a key is set, never the raw key.

| Credential | What it unlocks | Environment variables |
|---|---|---|
| **LLM API key** | AI triage filter, daily query planner | Generic `REDHARVEST_LLM_API_KEY`, or per-provider keys: `TOKENROUTER_API_KEY`, `OPENROUTER_API_KEY`, `DEEPSEEK_API_KEY`, `OPENAI_API_KEY`, `GROQ_API_KEY`, `TOGETHER_API_KEY`, `FIREWORKS_API_KEY`, `MISTRAL_API_KEY`, `XAI_API_KEY`, `GEMINI_API_KEY` / `GOOGLE_API_KEY` (Ollama is local/keyless) |
| **LLM provider / endpoint / model** | 12 OpenAI-compatible providers | `REDHARVEST_LLM_PROVIDER`, `REDHARVEST_LLM_BASE_URL`, `REDHARVEST_LLM_MODEL` |
| **Search API key** | AI web-search discovery and Live web search | `REDHARVEST_SEARCH_API_KEY` or provider-specific: `LANGSEARCH_API_KEY`, `TAVILY_API_KEY`, `BRAVE_API_KEY` / `BRAVE_SEARCH_API_KEY`, `SERPER_API_KEY`, `EXA_API_KEY` |
| **Search provider** | `langsearch` (default), `tavily`, `brave`, `serper`, `exa`, `generic` | `REDHARVEST_SEARCH_PROVIDER`, `REDHARVEST_SEARCH_BASE_URL` |
| **GitHub PAT** | Higher search limits, reliable GitHub Security Advisories, optional code search | `GITHUB_TOKEN` |
| **Server / paths** | Bind address, alternate directories | `REDHARVEST_HOST`, `REDHARVEST_PORT`, `REDHARVEST_CONFIG_DIR`, `REDHARVEST_DATA_DIR`, `REDHARVEST_PLUGINS_DIR`, `REDHARVEST_DESKTOP_DIR` |

- **Saving keys in the UI:** enter a key and press **Test**, **Fetch models**, or **Save** — successful Test/Fetch Models calls persist the form settings too, so a key is never lost just because you tested it instead of pressing Save. Saved keys clear from the input and show a masked hint; **Clear key** removes the stored key. Save/clear feedback is shown inline.
- **Default LLM:** `openai_compatible` → TokenRouter (`https://api.tokenrouter.com/v1`) with `deepseek/deepseek-v4.1-flash-1214-free`. Legacy `TOKENROUTER_API_KEY` / `DEEPSEEK_API_KEY` / `OPENAI_API_KEY` still work as fallbacks for this provider. Pick another provider in Settings and the base URL switches to its default endpoint (e.g. Ollama at `http://localhost:11434/v1`, keyless).
- **Default search:** LangSearch. RedHarvest sends `freshness: noLimit` by default because LangSearch's server-side freshness filter can drop pages without a `datePublished` field; recency is enforced locally instead.
- **Quota handling:** 429 responses that mention quota, balance or credit are treated as a non-retryable quota stall. Other transient errors retry with backoff.
- **Failure alerts:** expired, revoked, exhausted or unreachable credentials are classified (`auth`, `quota`, `rate_limit`, `network`, `server`, `config`, `error`) and shown as a banner, a dot on the Settings gear and a list inside the modal. A successful call or changing the credential clears the alert.

See `.env.example` for a documented template of every variable, and `config/sources.yaml → ai` for endpoints, timeouts and retry defaults.

---

## AI discovery

`ai_search` is what makes fresh, low-volume sources show up quickly. Each sweep it builds a bounded query list and runs it through the configured search provider:

1. **Source-watch queries** derived automatically from `web_index.seeds` (for example `EchoBlancos tradecraft`, `EchoBlancos research`), rotated two per run. Search engines often rank a brand's listing page above a brand-new article, so asking for the brand surfaces the listing.
2. **Daily LLM query planner** asks the configured model for fresh angles for today, cached per day in `data/cache/ai_query_plan.json`.
3. **Custom queries** from `ai_discovery.queries` or Settings replace the rotation when you want exact control (placeholders `{YEAR}`, `{MONTH}`, `{DATE}`, `{TODAY}`).
4. **Rotating built-in bank** of 38 offensive-security angles fills the remaining budget.

**Listing expansion** closes the search-index-lag gap. When a search hit is a listing or homepage (`/`, `/blog`, `/research`, `/tradecraft`, `/writeups`, …), RedHarvest fetches it, parses its fresh article links and emits the articles instead of the listing. If an article has a same-site `hreflang` alternate for `prefer_lang` (default `en`), the alternate is fetched and its title, description and language are used, so a Turkish default page with an `/en` alternate arrives in English with the `/en` URL. Expanded items are placed ahead of plain hits and capped by `max_candidates`. Social-network results (YouTube, LinkedIn, Reddit, …) are dropped as non-research noise.

Domains surfaced by search are added to the shared candidate pool so `web_index` and `rss_feed` can keep watching them. Discovery is bounded by `max_queries_per_run`, `results_per_query`, `max_candidates`, listing/link caps and per-URL caches; everything is configurable from **Settings → Discovery** or `config/sources.yaml → ai_discovery`.

**AI triage** (`plugins/filters/ai_triage`) is a separate, optional use of the LLM: it batches candidates, produces `keep`/drop, relevance 0–10, controlled tags, a summary and a one-line rationale, and caches verdicts per URL. Without an LLM key it passes items through untouched and the keyword filters remain the fallback.

---

## How it works

```
collect → dedupe → filter → tag → score → validate URLs → store → report → export
```

1. **Collect** — enabled collectors run concurrently in a thread pool; one failing source never breaks a sweep. Its error is recorded in the run report and source health. A running sweep can be cancelled from the UI (**Stop scan**) or `POST /api/refresh/cancel`; collectors and URL validation check the cancellation event and the run is stored with status `cancelled`.
2. **Dedupe** — URL normalization strips fragments, tracking parameters and `www.`; duplicates merge their `sources` and `origins`.
3. **Filter** — in order: `ai_triage` (optional), `keyword_matrix` (required offensive keyword unless AI keeps the item), `noise_excluder` (low-signal terms, off-topic/defensive content, awesome-lists, stale/forked/low-star repos, pure CTF write-ups, vendor marketing, non-English content without a PoC) and `topic_tagger`.
4. **Score** — high-weight keywords (+2, capped at 10), normal keywords (+1), low-weight terms (−2), GitHub stars (+2/+4 tiers), freshness (+2 within 48 h) and a code/PoC link (+1). The threshold defaults to 4; below-threshold items are dimmed in the UI, not hidden. Every item keeps its score breakdown.
5. **Validate** — survived items are checked with a parallel HEAD request (GET fallback on bot-blocking statuses); unreachable URLs are dropped.
6. **Store and report** — items are upserted by normalized URL; items excluded by current filters are removed on the next sweep, so tuning filters also cleans old noise. Each sweep writes a JSON report, updates source health and invokes output plugins (`json_export` writes `data/exports/`).

Topics are a controlled vocabulary of 18 tags: `maldev`, `evasion`, `c2`, `privesc`, `redteam`, `exploitdev`, `initial-access`, `persistence`, `lateral-movement`, `credential-access`, `opsec`, `edr-bypass`, `shellcode`, `injection`, `syscalls`, `amsi`, `etw`, `ad-attack`.

---

## Interface

- **Left sidebar** — brand, filter reset, topic chips, source toggles (plus a **Manage** link that jumps to the collector switches in Settings), date range (`24H / 7D / 30D / ALL`), watchlist, keyboard shortcuts, autostart toggle, and a **Contribute on GitHub** link to `https://github.com/0xz1nn/RedHarvest`.
- **Top bar** — search-mode switch (**Feed** / **All stored** / **Live web**), search input with clear/go, **Ardent | Arson** register switch, **light/dark** toggle, Settings (gear), **Scan** and **Stop scan** buttons, last refresh time.
- **Stats strip** — total items, fresh today, noise ratio and per-source health chips.
- **Feed rows** — source badge, priority score, AI badge and rationale, title, matched keywords/topics, metadata, date, archive link, save and share buttons. Watchlist hits pin to the top.
- **Saved tab** — full snapshots stored in SQLite that survive sweeps, filter changes and retention.
- **Detail drawer** — summary, raw description, metadata, score breakdown, matched terms, AI rationale and actions.
- **Settings modal**
  - **Sources & collectors** — enable/disable each of the five collectors; toggles persist in `data/collectors.json`.
  - **LLM** — pick one of 12 providers, edit base URL and model, fetch models, test, save or clear the key, see live health alerts.
  - **Topic keywords** — pick a topic, add keywords, remove them as chips.
  - **Search** — provider, key, base URL (for generic), test.
  - **Discovery** — query planner, custom queries, result/candidate/freshness limits, listing expansion.
- **Keyboard** — `R` scan, `/` search, `W` watchlist, `A` archive, `V` toggle register, `S` save, `Esc` close.

### Themes, registers and color mode

| Register | Theme | Palette | Typography | Motif |
|---|---|---|---|---|
| `arson` (default) | `rudra` | red accent `#ff2d2d` | clean sans/mono mix | minimal |
| `ardent` | `advaita` | gold `#d4a24c` | serif headings | minimal |

Both registers carry an identical 172-key label set; the UI swaps labels, accent palette, brand mark and favicon instantly. Parity is enforced by the smoke test. Light/dark is a separate persisted preference stored as `mode` in `data/prefs.json` (default `light`); the theme plugins keep their original contract (`advaita --bg == "#0b0b0d"`, `rudra --accent == "#ff2d2d"`).

### Launch behavior

Every GUI launch shows a short full-screen launch banner in the current register (Arson: *"The hunt begins…"*; Ardent: *"Rest in ekāgratā; let the signals arise and pass."*), typed out letter by letter with a blinking caret and dismissed by any input or after three seconds of inactivity once typing finishes. It is tied to the server launch ID so it appears on each app start and on login, but not on a page reload within the same run.

On Windows, the first GUI launch seeds `config/` and `plugins/` beside the executable, creates `data/`, registers login autorun (`RedHarvest.exe --window --auto-collect`) and adds a Desktop shortcut. Both defaults are remembered if you turn them off. Headless runs never touch the registry or Desktop. Every GUI launch opens the UI and starts a background collection sweep immediately; closing the window during a sweep exits immediately and the interrupted run is marked failed and cleaned up later.

---

## Configuration

All configuration lives in `config/` and is re-read per request or sweep. Restart after adding a plugin.

| File | Purpose |
|---|---|
| `config/sources.yaml` | Server settings, GitHub/RSS/web-index/CVE source configuration, AI endpoints and `ai_discovery` tuning. |
| `config/filters.yaml` | Keyword matrix, exclusion rules, scoring weights, URL validation and topic tag rules. |
| `config/vocab.yaml` | Both 172-key label registers, fixed labels, topic vocabulary, default register, default color mode and theme mapping. |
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
- **Track your own repo** — add a custom discovery query such as `repo:0xz1nn/RedHarvest`.
- **Add topic keywords** — open **Settings → Topic keywords**; entries are stored in `data/topics.json`, merged into filtering/tagging at scan time and never rewrite `config/filters.yaml`.
- **Toggle a source** — flip its switch in **Settings → Sources & collectors** (`data/collectors.json`) or disable it in `config/plugins.yaml`.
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
| `GET` | `/api/bootstrap` | Vocab registers, themes, source definitions, collectors, topic keywords, saved count, prefs, launch ID and AI status for the UI. |
| `GET` | `/api/items` | Feed query: `source`, `topic`, `range` (`24h\|7d\|30d\|all`), `q` (multi-word AND), `scope` (`feed\|all`; `all` ignores source/topic/range), `limit`, `offset`; returns enriched items, watchlist hits and filter state. |
| `GET` | `/api/stats` | Totals by source/topic, latest run and report summary. |
| `GET` | `/api/sources/health` | Per-collector state (`ok`, `degraded`, `down`, `disabled`, `pending`), errors and warnings. |
| `POST` | `/api/refresh` | Start a background sweep; returns immediately. |
| `POST` | `/api/refresh/cancel` | Request cooperative cancellation of the running sweep (`{cancelling, running, state}`). |
| `GET` | `/api/refresh/status` | Whether a sweep is running and the latest run summary. |
| `POST` | `/api/search/live` | Custom/live web search through the configured search provider (`{query, count?, freshness_days?}`); returns normalized results; 400 if query is empty or provider not ready. |
| `GET` / `POST` / `DELETE` | `/api/watchlist[/{id}]` | List, add (`{kind: "global"\|"topic", value}`) or remove watch entries. |
| `GET` / `POST` / `DELETE` | `/api/saved[/{saved_id}]` | List, snapshot (`{item_id}`) or remove saved items. |
| `GET` / `POST` / `DELETE` | `/api/prefs` | Read or set `{vocab?, mode?}` (`DELETE` resets to defaults; legacy register names are accepted). |
| `GET` / `POST` / `DELETE` | `/api/collectors` | List collectors with enabled state; `POST {name, enabled}` persists a toggle in `data/collectors.json`; `DELETE` clears overrides. |
| `GET` / `POST` / `DELETE` | `/api/topics/keywords` | List custom topic keywords; `POST {topic, keyword}` adds; `DELETE ?topic=&keyword=` removes (stored in `data/topics.json`). |
| `GET` / `POST` | `/api/autostart` | Read or toggle Windows login autostart (`{enabled}`). |
| `GET` / `POST` / `DELETE` | `/api/ai/settings` | Read redacted AI settings + health; save LLM/search/discovery config; delete local keys and reset. |
| `GET` | `/api/ai/status` | Current AI health snapshot and readiness flags. |
| `POST` | `/api/ai/models` | List models from the configured LLM endpoint. |
| `POST` | `/api/ai/test` | Live-test the LLM or search configuration (`{section: "llm"\|"search", config?}`). |

`POST /api/ai/settings` accepts `{llm?, search?, discovery?}`. A non-empty `api_key` replaces the stored key, an omitted/empty key keeps it, and `clear_key: true` removes it. Discovery values are validated and clamped; credential or endpoint changes clear stale health alerts. Raw keys are never returned, logged or written to health files.

---

## Extending RedHarvest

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
| Collectors | `github_search`, `rss_feed`, `web_index`, `cve_feed`, `ai_search` |
| Filters | `ai_triage` (order 5), `keyword_matrix` (10), `noise_excluder` (20), `topic_tagger` (30) |
| Themes | `advaita`, `rudra` |
| Outputs | `json_export` |

Other extension points:

- **New search provider** — subclass `SearchProvider` in `core/ai_search.py`, decorate with `@register_provider`, and implement `search(...)`. It becomes available in config, environment and the Settings UI automatically.
- **New LLM provider** — the client speaks the OpenAI-compatible `/chat/completions` and `/models` protocol; add the provider to `core/ai_settings.py` (name, base URL, env key) and the UI base-URL map.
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
├── RedHarvest.exe           # prebuilt Windows x64 executable
├── redharvest.py            # launcher: GUI/browser/headless, --collect, autostart
├── redharvest.spec          # PyInstaller one-file spec
├── build.ps1 / build.sh     # build dist/RedHarvest.exe or dist/RedHarvest
├── run.ps1 / run.sh         # create venv, install deps, run or collect
├── Makefile                 # setup / run / collect / test / build shortcuts
├── requirements*.txt        # runtime and build dependencies
├── .env.example / .gitignore
├── assets/                  # source artwork, generated icons
├── config/                  # sources, filters, vocab, plugins
├── core/                    # config, models, registry, pipeline, db, AI layer, prefs, collector, topic keywords, logging
├── plugins/
│   ├── collectors/          # github_search, rss_feed, web_index, cve_feed, ai_search
│   ├── filters/             # ai_triage, keyword_matrix, noise_excluder, topic_tagger
│   ├── themes/              # advaita, rudra
│   └── outputs/             # json_export
├── scripts/                 # collect.py, smoke tests, icon generator, systemd/cron files
├── web/                     # FastAPI server, single-page UI, styles, icons
└── .github/workflows/       # CI: source tests + Windows/Linux builds + release asset
```

`FILES.md` contains a per-file inventory.

---

## Development

### Runtime data

Runtime state lives in `data/` next to the executable or project root (override with `REDHARVEST_DATA_DIR`) and is excluded from version control:

- `redharvest.db` — SQLite WAL database (`items`, `watchlist`, `saved`, `source_health`, `runs`, `meta`)
- `ai.json` — local AI settings and keys (write-only via the API)
- `ai_health.json` — last AI health per section, no secrets
- `prefs.json` — selected register (`vocab`) and color mode (`mode`); plus `autostart.json`, `desktop_shortcut.json`
- `collectors.json` — per-collector enable/disable overrides from Settings
- `topics.json` — custom topic keywords from Settings
- `reports/run-*.json`, `exports/latest_*.json`, `logs/collector.log`
- `cache/` — candidates, feed probes, article metadata, AI triage verdicts, query plan and search history

Back up `redharvest.db` (and `ai.json` if you want to keep keys) to preserve saved items and configuration. Delete `prefs.json` to reset the look, or use **Clear key** in Settings to remove stored AI credentials.

### Tests

```bash
python scripts/smoke_test.py                           # offline contract checks (UI, API, config, AI layer, cancel, search)
python scripts/exe_smoke_test.py dist/RedHarvest.exe   # built binary checks (Windows)
python scripts/exe_smoke_test.py dist/RedHarvest       # built binary checks (Linux / macOS)
```

The in-process suite is fully offline and hermetic: it runs against a throwaway `REDHARVEST_DATA_DIR` with seeded fixture items and a fixture run report, never reading or mutating your real `data/`, and cleans up afterwards. It covers UI assets, vocabulary parity, item filters and multi-word search, unfiltered stored search, live-search endpoint, refresh cancellation, collector toggles, custom topic keywords and their filter/tagger merge, prefs mode and legacy register mapping, web-index metadata and language alternates, watchlist/saved, autostart and desktop-shortcut behavior (Windows actions are skipped on Linux/macOS), the entire AI layer (settings, provider-agnostic env keys, health classification, retry/quota handling, search adapters, triage, query planner, source-watch queries, listing expansion) and the AI endpoints. The executable suite boots the binary headless in a throwaway directory, verifies the UI/API/plugins/SQLite/prefs/collectors/topic-keywords, saves an AI key, restarts the exe against the same data and confirms keys, prefs, collector toggles and topic keywords survive, clears them, and cleans up after itself.

### Build

```powershell
# Windows
.\build.ps1 -Clean        # -> dist\RedHarvest.exe, windowed single-file build
```

```bash
# Linux / macOS (produces dist/RedHarvest)
./build.sh --clean

# Make shortcuts (Linux / macOS)
make build                # runs ./build.sh
make test                 # runs scripts/smoke_test.py
make exe-test             # runs scripts/exe_smoke_test.py dist/RedHarvest
```

Dependencies are split between `requirements.txt` (runtime) and `requirements-build.txt` (PyInstaller, Pillow). The spec bundles `web/`, `config/`, `plugins/`, the app icon (Windows/macOS) and the hidden imports used by plugins loaded at runtime. The spec uses the `.ico` icon on Windows, `.icns` on macOS when `assets/redharvest.icns` is present, and no icon on Linux; the Windows build is windowed while Linux/macOS builds keep console output for CLI flags. After rebuilding, run `scripts/exe_smoke_test.py` against the new binary and copy `dist\RedHarvest.exe` to `RedHarvest.exe` at the repository root if you ship the prebuilt copy.

The GitHub Actions workflow `.github/workflows/build-exe.yml` runs on pushes, pull requests and manual dispatch: it executes the source smoke suite on Linux, builds and smoke-tests `RedHarvest.exe` on `windows-latest`, builds and smoke-tests the single-file Linux binary on `ubuntu-latest`, uploads both as artifacts, and attaches `RedHarvest.exe` to GitHub Releases for `v*` tags.

### Regenerating artwork

Edit `assets/hacker-source.png` or `assets/vedanta-source.jpg` (legacy filenames kept so icon references and tests stay stable) and run:

```bash
python scripts/make_icons.py    # requires Pillow
```

This regenerates the themed icons, favicons and backdrops used by the app, asset folders and PyInstaller spec.

### Scheduling

The server is separate from collection, so scheduled sweeps are simple:

- **Linux:** `scripts/redharvest.service`, `scripts/redharvest.timer` (every four hours, persistent, jitter) and optional `scripts/redharvest-web.service`; use an environment file at `/etc/redharvest.env`.
- **cron:** `scripts/redharvest.cron` (`17 */4 * * *`), logging to `data/logs/cron.log`.
- **Windows Task Scheduler:** run `RedHarvest.exe --collect --quiet` or `powershell -ExecutionPolicy Bypass -File run.ps1 collect` every four hours.

---

## Limitations and security notes

- **Local-first, no built-in authentication.** The server binds `127.0.0.1:8787` by default. If you expose it beyond localhost, put it behind an authenticated reverse proxy.
- **Secrets stay local.** Keys live in `data/ai.json` or the environment, are never returned by the API and are redacted from health and error messages. `.env`, `data/`, `.venv/`, `build/` and `dist/` are git-ignored.
- **No social-media scraping.** AI search drops social-network hits (YouTube, LinkedIn, Reddit, …) so discovery stays focused on repos, blogs and advisories.
- **Discovery is bounded by design.** There is no internet-wide crawling; candidates, probes, listings, LLM calls and query counts all have limits and caches. A brand-new blog that is never seeded, never indexed and never linked from anything crawled has no path in — add it to `web_index.seeds` or custom queries for guaranteed coverage.
- **Heuristics and third parties can be wrong.** Filters can misclassify, and search providers, GitHub, NVD and feeds can rate-limit or go down. RedHarvest records warnings and degrades gracefully rather than failing the whole sweep.
- **Prebuilt executable is platform-specific.** `RedHarvest.exe` is Windows-only; build on Linux or macOS with `build.sh` for a native single-file binary.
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

Issues and pull requests are welcome at [github.com/0xz1nn/RedHarvest](https://github.com/0xz1nn/RedHarvest). Before opening a PR, run `scripts/smoke_test.py` (and `scripts/exe_smoke_test.py` if you changed packaging or the launcher), keep both vocabulary registers in sync, and update `FILES.md` and this README when you add a plugin or config field.
