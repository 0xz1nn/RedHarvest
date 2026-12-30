# Neti — clean project inventory

This is the clean, commit-ready source tree (100 files including the prebuilt `Neti.exe`).
Runtime folders (`data/`, `.venv/`, `build/`, `dist/`, `__pycache__/`, `.env`) are excluded by
`.gitignore` and are not part of this copy.

## Root

| File | Purpose |
|---|---|
| `Neti.exe` | Prebuilt Windows x64 single-file executable (matches current source; track in git for direct download). |
| `neti.py` | Launcher: native window / browser / headless server, startup sweep, `--collect`, autostart, `--version`. |
| `neti.spec` | PyInstaller one-file spec (bundles `web/`, `config/`, `plugins/`, icon, hidden imports). |
| `build.ps1` / `build.sh` | Build `dist\Neti.exe` (Windows) / `dist/Neti` (Linux/macOS). |
| `run.ps1` / `run.sh` | Dev launchers: create venv, install deps, serve or `collect`. |
| `Makefile` | setup / run / collect / test / clean / build / exe-test shortcuts. |
| `requirements.txt` | Runtime dependencies (FastAPI, uvicorn, httpx, PyYAML, feedparser, bs4, dateutil, pywebview). |
| `requirements-build.txt` | Build-time dependencies (PyInstaller, Pillow). |
| `.env.example` | Template for all environment variables/tokens (GitHub, LLM, search, X, server, dirs). |
| `.gitignore` | Excludes venv, caches, `.env`, `data/`, `build/`, `dist/`. |
| `README.md` | Complete project manual: features, tokens, pipeline, UI, API, plugins, config, testing, build, roadmap. |
| `FILES.md` | This inventory. |

## `config/`

| File | Purpose |
|---|---|
| `sources.yaml` | App/server settings, GitHub, RSS, web_index seeds, X, CVE/NVD gate, AI defaults, `ai_discovery` settings. |
| `filters.yaml` | Keyword matrix (6 categories), exclusions, scoring, URL validation, topic tagger rules. |
| `vocab.yaml` | 128-key `hacker` and `vedanta` label registers (parity-checked), fixed labels, 18 topic tags, theme mapping/defaults. |
| `plugins.yaml` | Plugin enable/disable + per-plugin config overrides (deep-merged over base config). |

## `core/`

| File | Purpose |
|---|---|
| `__init__.py` | Package init. |
| `config.py` | YAML loading, `${ENV}` expansion, config/data/plugin paths, app settings. |
| `models.py` | `Item` contract, URL normalization, date helpers. |
| `registry.py` | Directory plugin discovery, base classes (`CollectorPlugin`, `FilterPlugin`, `ThemePlugin`, `OutputPlugin`), registry errors. |
| `pipeline.py` | Sweep orchestration: collect → dedupe → filters → validate → store → report → outputs; run tracking/health. |
| `db.py` | SQLite (WAL) schema + queries: `items`, `watchlist`, `saved`, `source_health`, `runs`, `meta`. |
| `candidates.py` | Bounded shared candidate site/repo pool with origin tracking and caching. |
| `watchlist.py` | Hit computation: global substring terms + exact topic locks. |
| `summarize.py` | Rule-based summary enrichment (AI summary becomes lead when present). |
| `textutil.py` | Case/punctuation-tolerant term matching, phrase stripping, language heuristics. |
| `ai_settings.py` | Provider-agnostic LLM/search/discovery settings: `data/ai.json` > env > `sources.yaml`; write-only key store, `redacted()` hints, validation/clamping. |
| `ai_llm.py` | OpenAI-compatible chat client: JSON mode, reasoning-content tolerance, retries with backoff/Retry-After, quota-429 stall detection, health recording, `list_models()`, `test_llm()`. |
| `ai_search.py` | Search adapter registry: LangSearch (`noLimit` default, freshness opt-in), Tavily, Brave, Serper, Exa, generic JSON; normalized candidates; `test_search()`. |
| `ai_health.py` | Persistent AI health store (`data/ai_health.json`, no secrets): classify `auth`/`quota`/`rate_limit`/`network`/`server`/`config`/`error`, record success/failure, `snapshot()` with active alerts. |
| `autostart.py` | Windows HKCU Run entry management, default-on first-launch logic, remembered opt-out. |
| `desktop_shortcut.py` | First-launch Desktop `Neti.lnk` creation, marker file, `NETI_DESKTOP_DIR` override. |
| `prefs.py` | Persists selected register/theme in `data/prefs.json`; corrupt-file tolerant. |
| `logging_setup.py` | Console + rotating file logger (`data/logs/collector.log`, 2 MB × 3). |

## `plugins/` — 13 plugins (26 files)

Format: `plugins/<type>/<name>/{manifest.yaml,plugin.py}`.

**Collectors (6)**
- `github_search` — `pushed:` query templates, >1000-result window splitting, seed README mining, fork/archive/stale filtering, optional code search and candidate repos.
- `rss_feed` — configured feeds, auto-discovery probes (cached/persisted), reference expansion, metadata extraction.
- `web_index` — feedless blogs: seeds, listing/robots/sitemap discovery, metadata parse, `hreflang` alternate following, article/site/candidate caches, reference expansion.
- `cve_feed` — NVD 2.0 recent gzip gated by CISA KEV/exploitation terms, Exploit-DB RSS, GitHub Security Advisories, header rotation/retries.
- `ai_search` — source-watch brand queries + daily LLM planner + rotating 38-angle bank; listing expansion with preferred-language alternate refetch; candidate-pool feedback; recency + health recording.
- `x_twitter` — optional X API v2 / RSSHub / syndication (disabled by default).

**Filters (4)**
- `ai_triage` (order 5) — LLM keep/drop, relevance, validated tags, summary, rationale; per-URL cache; bounded calls; pass-through without credentials.
- `keyword_matrix` (order 10) — offensive keyword gate + explainable scoring; AI-kept bypass.
- `noise_excluder` (order 20) — low-signal, off-topic, awesome-list, CTF, marketing, non-English, repo quality exclusions.
- `topic_tagger` (order 30) — controlled 18-tag mapping + AI tag merge.

**Themes (2)**
- `advaita` — Vedanta gold serif palette/bindu.
- `rudra` — Hacker red mono palette/scanlines.

**Outputs (1)**
- `json_export` — writes `data/exports/latest_items.json` and `latest_report.json` after sweeps.

## `web/`

| File | Purpose |
|---|---|
| `server.py` | FastAPI app: static UI, item/watchlist/saved/stats/health/refresh/prefs/autostart APIs, full AI settings/status/models/test endpoints, bootstrap. |
| `index.html` | Single-page shell, launch-banner gate, AI settings modal, discovery fieldsets, alert strip. |
| `app.js` | UI logic: vocab/theme toggle, feed, filters, multi-word search, drawer, watchlist, saved, share, AI settings/alerts/status polling, keyboard shortcuts. |
| `styles.css` | Layout, theme tokens/motifs, alert banner/discovery styling, responsive rules. |
| `hacker-bg.png` | Hacker/rudra candle backdrop. |
| `icon-{hacker,vedanta}-{64,192,512}.png`, `favicon-{hacker,vedanta}.ico`, `favicon-*-32.png`, `apple-touch-icon-*.png` | Per-register icons/favicons. |
| `icon-64/192/512.png`, `favicon.ico`, `favicon-32.png`, `apple-touch-icon.png` | Default (Hacker) aliases. |

## `scripts/`

| File | Purpose |
|---|---|
| `collect.py` | Standalone sweep CLI for cron/systemd/Task Scheduler (`--quiet`, `--json`). |
| `smoke_test.py` | In-process offline contract test (142 checks): UI/vocab/bootstrap/banner gate, item filters/search, web_index metadata/expansion, watchlist/saved/prefs, autostart/shortcut/startup-sweep, full AI layer (settings, health, retries, adapters, triage, ai_search planner/watch/listing expansion, AI endpoints). |
| `exe_smoke_test.py` | Boots built `Neti.exe` headless in a throwaway dir/port/Desktop and verifies UI/API/plugins/SQLite/prefs/autostart/AI settings + discovery/health/status/version (35 checks), kills tree, cleans up. |
| `make_icons.py` | Regenerates icons, favicons, backdrops from `assets/` (requires Pillow). |
| `neti.service`, `neti.timer`, `neti-web.service`, `neti.cron` | systemd units + cron line (every 4 h). |

## `assets/`

| File | Purpose |
|---|---|
| `hacker-source.png` | Red ritual candles source art (Hacker default icon/backdrop). |
| `vedanta-source.jpg` | Warm diya source art (Vedanta only). |
| `neti.png`, `neti.ico` | Generated default/Hacker app icon. |
| `neti-vedanta.png`, `neti-vedanta.ico` | Generated Vedanta icon. |

## `.github/`

| File | Purpose |
|---|---|
| `workflows/build-exe.yml` | CI on `windows-latest`: builds `Neti.exe`, runs exe smoke test, uploads artifact, attaches to release on `v*` tags. |

## Quick git add

`.gitignore` already excludes runtime/build/secret paths, so:

```bash
git add .
git commit -m "Initial commit: Neti local offensive-security intelligence collector"
```
