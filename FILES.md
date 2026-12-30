# RedHarvest — clean project inventory

This is the clean, commit-ready source tree (including the prebuilt `RedHarvest.exe`).
Runtime folders (`data/`, `.venv/`, `build/`, `dist/`, `__pycache__/`, `.env`) are excluded by
`.gitignore` and are not part of this copy.

## Root

| File | Purpose |
|---|---|
| `RedHarvest.exe` | Prebuilt Windows x64 single-file executable (matches current source; track in git for direct download). |
| `redharvest.py` | Launcher: native window / browser / headless server, startup sweep, `--collect`, autostart, `--version`. |
| `redharvest.spec` | PyInstaller one-file spec (bundles `web/`, `config/`, `plugins/`, icon, hidden imports). |
| `build.ps1` / `build.sh` | Build `dist\RedHarvest.exe` (Windows) / `dist/RedHarvest` (Linux/macOS). |
| `run.ps1` / `run.sh` | Dev launchers: create venv, install deps, serve or `collect`. |
| `Makefile` | setup / run / collect / test / clean / build / exe-test shortcuts. |
| `requirements.txt` | Runtime dependencies (FastAPI, uvicorn, httpx, PyYAML, feedparser, bs4, dateutil, pywebview). |
| `requirements-build.txt` | Build-time dependencies (PyInstaller, Pillow). |
| `.env.example` | Template for all environment variables/tokens (`REDHARVEST_*`, GitHub, LLM, search, dirs). |
| `.gitattributes` | Normalizes text line endings (LF in repo; CRLF for `.ps1`/`.bat`/`.cmd`) and marks binary assets. |
| `.gitignore` | Excludes venv, caches, `.env`, `data/`, `build/`, `dist/`. |
| `README.md` | Complete project manual: features, tokens, pipeline, UI, API, plugins, config, testing, build, roadmap. |
| `FILES.md` | This inventory. |

## `config/`

| File | Purpose |
|---|---|
| `sources.yaml` | App/server settings, GitHub, RSS, web_index seeds, CVE/NVD gate, AI defaults, `ai_discovery` settings. |
| `filters.yaml` | Keyword matrix (6 categories), exclusions, scoring, URL validation, topic tagger rules. |
| `vocab.yaml` | 172-key `arson` and `ardent` label registers (parity-checked), fixed labels, 18 topic tags, theme mapping/defaults (`default_mode: light`); legacy `hacker`/`vedanta` register names map on load. |
| `plugins.yaml` | Plugin enable/disable + per-plugin config overrides (deep-merged over base config). |

## `core/`

| File | Purpose |
|---|---|
| `__init__.py` | Package init. |
| `config.py` | YAML loading, `${ENV}` expansion, config/data/plugin paths, app settings, `redharvest.db` path, `REDHARVEST_*` env lookup. |
| `models.py` | `Item` contract, URL normalization, date helpers. |
| `registry.py` | Directory plugin discovery (`redharvest_plugin_*`), base classes (`CollectorPlugin`, `FilterPlugin`, `ThemePlugin`, `OutputPlugin`), registry errors. |
| `pipeline.py` | Sweep orchestration: collect → dedupe → filters → validate → store → report → outputs; run tracking/health; cooperative cancellation (`RunCancelled`, `cancel_refresh`, `_check_cancel`). |
| `db.py` | SQLite (WAL) schema + queries: `items`, `watchlist`, `saved`, `source_health`, `runs`, `meta`. |
| `candidates.py` | Bounded shared candidate site/repo pool with origin tracking and caching. |
| `watchlist.py` | Hit computation: global substring terms + exact topic locks. |
| `summarize.py` | Rule-based summary enrichment (AI summary becomes lead when present). |
| `textutil.py` | Case/punctuation-tolerant term matching, phrase stripping, language heuristics. |
| `ai_settings.py` | Provider-agnostic LLM/search/discovery settings: 12 OpenAI-compatible LLM providers with default base URLs + per-provider env keys (generic `REDHARVEST_LLM_API_KEY` plus provider fallbacks), search providers and discovery; `data/ai.json` > env (`REDHARVEST_*`) > `sources.yaml`; write-only key store, `redacted()` hints, validation/clamping, save errors wrapped as `ValueError`. |
| `ai_llm.py` | OpenAI-compatible chat client: JSON mode, reasoning-content tolerance, retries with backoff/Retry-After, quota-429 stall detection, health recording, `list_models()`, `test_llm()`. |
| `ai_search.py` | Search adapter registry: LangSearch (`noLimit` default, freshness opt-in), Tavily, Brave, Serper, Exa, generic JSON; normalized candidates; `test_search()`; `live_search()` for custom/live queries. |
| `ai_health.py` | Persistent AI health store (`data/ai_health.json`, no secrets): classify `auth`/`quota`/`rate_limit`/`network`/`server`/`config`/`error`, record success/failure, `snapshot()` with active alerts. |
| `autostart.py` | Windows HKCU Run entry management (`RedHarvest`), default-on first-launch logic, remembered opt-out. |
| `desktop_shortcut.py` | First-launch Desktop `RedHarvest.lnk` creation, marker file, `REDHARVEST_DESKTOP_DIR` override. |
| `prefs.py` | Persists selected register (`vocab`, legacy `hacker`/`vedanta` aliases normalized) and color mode (`mode`, `light`/`dark`, default `light`) in `data/prefs.json`; atomic writes, corrupt-file tolerant. |
| `collector_prefs.py` | Per-collector enable/disable overrides persisted in `data/collectors.json`, layered over `config/plugins.yaml` by `pipeline.enabled_collectors`. |
| `topic_keywords.py` | User-managed per-topic keywords in `data/topics.json`; validates against `topic_vocab`, dedupes; `apply_to_filters()` deep-copies filter config to inject `user_<topic>` categories + topic-tagger rules at scan time without touching `config/filters.yaml`. |
| `logging_setup.py` | Console + rotating file logger (`data/logs/collector.log`, 2 MB × 3), logger `redharvest`. |

## `plugins/` — 12 plugins (24 files)

Format: `plugins/<type>/<name>/{manifest.yaml,plugin.py}`.

**Collectors (5)**
- `github_search` — `pushed:` query templates, >1000-result window splitting, seed README mining, fork/archive/stale filtering, optional code search and candidate repos.
- `rss_feed` — configured feeds, auto-discovery probes (cached/persisted), reference expansion, metadata extraction.
- `web_index` — feedless blogs: seeds, listing/robots/sitemap discovery, metadata parse, `hreflang` alternate following, article/site/candidate caches, reference expansion.
- `cve_feed` — NVD 2.0 recent gzip gated by CISA KEV/exploitation terms, Exploit-DB RSS, GitHub Security Advisories, header rotation/retries.
- `ai_search` — source-watch brand queries + daily LLM planner + rotating 38-angle bank; listing expansion with preferred-language alternate refetch; candidate-pool feedback; recency + health recording; social hosts dropped.

**Filters (4)**
- `ai_triage` (order 5) — LLM keep/drop, relevance, validated tags, summary, rationale; per-URL cache; bounded calls; pass-through without credentials.
- `keyword_matrix` (order 10) — offensive keyword gate + explainable scoring; AI-kept bypass.
- `noise_excluder` (order 20) — low-signal, off-topic, awesome-list, CTF, marketing, non-English, repo quality exclusions.
- `topic_tagger` (order 30) — controlled 18-tag mapping + AI tag merge.

**Themes (2)**
- `advaita` — Ardent gold serif palette (theme contract preserved; serves register `ardent`).
- `rudra` — Arson red palette (theme contract preserved; serves register `arson`).

**Outputs (1)**
- `json_export` — writes `data/exports/latest_items.json` and `latest_report.json` after sweeps.

## `web/`

| File | Purpose |
|---|---|
| `server.py` | FastAPI app (`RedHarvest` 2.0.0): static UI, item/watchlist/saved/stats/health/refresh + cancel, live search, prefs (`vocab`+`mode`), collectors toggle API, topic keyword API, autostart, AI settings/status/models/test endpoints, bootstrap. |
| `index.html` | Single-page RedHarvest shell: left sidebar with compact two-column topics list, sources + Manage link, date range, watchlist, shortcuts, autostart, register toggle and contribution link; compact top-right search cluster (mode tabs + input, Enter to search), Scan/Stop + theme/gear-settings controls; compact stats strip; settings modal (collector toggles, topic keywords, LLM/search/discovery), drawer, toast, typed launch-banner gate. |
| `app.js` | UI logic: vocab/theme/light-dark persistence (legacy register aliases), search modes (feed / all stored / live web), scan + stop polling, feed, filters, drawer, watchlist, saved, share, collector toggles, topic keyword chips, AI settings/alerts/status polling, provider-aware base URL defaults, key save-on-test/fetch + clear-key, keyboard shortcuts. |
| `styles.css` | Clean soft-card layout, red accent tokens, light/dark color modes via `body[data-color-mode]`, responsive rules, drawer/settings/toast/banner styling; no background image. |
| `icon-{hacker,vedanta}-{64,192,512}.png`, `favicon-{hacker,vedanta}.ico`, `favicon-*-32.png`, `apple-touch-icon-*.png` | Per-register icons/favicons (legacy filenames kept; `hacker`* serves `arson`, `vedanta`* serves `ardent`). |
| `icon-64/192/512.png`, `favicon.ico`, `favicon-32.png`, `apple-touch-icon.png` | Default (`arson`/rudra) aliases. |

## `scripts/`

| File | Purpose |
|---|---|
| `collect.py` | Standalone sweep CLI for cron/systemd/Task Scheduler (`--quiet`, `--json`). |
| `smoke_test.py` | Hermetic in-process offline contract test (temporary `REDHARVEST_DATA_DIR`, seeded fixture items/report): UI/vocab/bootstrap/banner gate, RedHarvest rebrand, 5 collectors (no X), item filters/search + unfiltered `scope=all`, refresh cancellation, live-search endpoint, prefs mode/register aliases, collector toggles, topic keyword persistence + filter/tagger merge, filters.yaml hash, web_index metadata/expansion, watchlist/saved, autostart/shortcut/startup-sweep (Windows shortcut actions skipped on Linux/macOS), full AI layer and AI endpoints. |
| `exe_smoke_test.py` | Boots a built `RedHarvest.exe` / `dist/RedHarvest` headless in a throwaway dir/port/Desktop and verifies UI/API/plugins/SQLite/prefs/collectors/topic-keywords/search/cancel/stop, saves an AI key, restarts the exe and confirms key/prefs/collector/keyword persistence, clears keys, checks `--version`, kills tree, cleans up. |
| `make_icons.py` | Regenerates icons and favicons from `assets/` (requires Pillow); no backdrop image. |
| `redharvest.service`, `redharvest.timer`, `redharvest-web.service`, `redharvest.cron` | systemd units + cron line (every 4 h). |

## `assets/`

| File | Purpose |
|---|---|
| `hacker-source.png` | Red ritual candles source art (default/`arson` icon source; legacy filename). |
| `vedanta-source.jpg` | Warm diya source art (`ardent` icon source; legacy filename). |
| `redharvest.png`, `redharvest.ico` | Generated default/`arson` app icon. |
| `redharvest-vedanta.png`, `redharvest-vedanta.ico` | Generated `ardent` icon (legacy filename). |

## `.github/`

| File | Purpose |
|---|---|
| `workflows/build-exe.yml` | CI: source smoke tests on `ubuntu-latest`; builds + smoke-tests `RedHarvest.exe` on `windows-latest` and `dist/RedHarvest` on `ubuntu-latest`; uploads both artifacts and attaches `RedHarvest.exe` to releases on `v*` tags. |

## Quick git add

`.gitignore` already excludes runtime/build/secret paths, so:

```bash
git add .
git commit -m "RedHarvest: update"
```
