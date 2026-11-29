# Patch Plan — MC Log Dashboard

Source: code review of 2026-11-29 (score **6/10**).
Purpose: feed this file as the prompt for the next patch. Tasks are ordered by
severity; each one has the file/line, the problem, what to implement, and how to
prove it is fixed.

---

## 0. Context for the agent

**Stack:** FastAPI (`backend/main.py`) + log parser (`backend/parse/parser.py`) +
framework-free frontend (`frontend/*`) + Docker.

**Current state (measured on the 32 AMP logs in `sample-logs/`):**

| Metric | Value |
|---|---|
| events parsed | 2,069 |
| boot attempts | 59 |
| distinct dates | **1** (all `2026-11-29`) — should be 17 (`2026-11-08`..`2026-11-29`) |
| exact duplicate events | **219** (~10.6%) |
| total playtime | **36.0 h** — should be **~175 h** |
| tests | 0 |

**Ground rules**

- Keep both run modes working: `uvicorn backend.main:app` from repo root, and
  Docker (`docker compose up -d --build`).
- No new runtime dependencies (dev-only deps are fine).
- UI strings stay in pt-BR; keep the existing code style (comments in PT, small
  helpers, no frameworks, no build step).
- Never commit contents of `sample-logs/` or `data/links.json` (they contain
  player names/chat).
- Do not change the parser's public API (`parse_logs`, `compute_sessions`,
  `Event`, `StartupAttempt`) without updating all call sites.
- Run the acceptance checks after each phase; do not batch everything into one
  unverified commit.

**Verify commands**

```bash
# parser only
python - <<'PY'
from pathlib import Path
from backend.parse.parser import parse_logs
ev, st, _ = parse_logs(Path("sample-logs"))
print(len(ev), sorted({e.ts.date().isoformat() for e in ev})[:3], len(st))
PY

# API
uvicorn backend.main:app --port 8000   # then curl /api/status
pytest -q

# Docker
docker compose up -d --build && docker compose ps
docker compose port mc-log-dashboard 8000
```

---

## P0 — wrong data (fix first)

### P0-1 · AMP log filenames are never recognized → every event lands on today

**Where:** `backend/parse/parser.py:46` (`AMP_NAME_RE`), `_file_date` at `:133-143`

**Problem:** the regex expects `AMPLOG_2026-11-25_00-00-00.log` (underscore
between date and time), but real AMP files use a **space**:
`AMPLOG_2026-11-25 00-00-00.log`. No file matches, so `_file_date` silently
falls back to the file's **mtime**, and all 2,069 events get the same date.
Every date filter, the "hoje/7 dias/30 dias" chips, `date_min/date_max` and the
playtime report are wrong.

**Implement**

1. Accept both separators and optional gzip:
   ```python
   AMP_NAME_RE = re.compile(
       r"^AMPLOG_(\d{4}-\d{2}-\d{2})[ _]\d{2}-\d{2}-\d{2}\.log(\.gz)?$",
       re.IGNORECASE,
   )
   ```
2. In `_file_date`, when the name matches neither AMP nor rotated pattern **and
   is not `latest.log`**, return the mtime date but also record a parser warning
   (`"nome de arquivo sem data reconhecida: X (usando mtime)"`). `_file_date`
   currently cannot emit warnings, so either return `(date, warning|None)` or
   collect warnings in `parse_logs` where the fallback is detected.
3. Do not guess dates from mtime for `latest.log` only — that case stays as is
   and must be documented in the README limitations.

**Acceptance**

- `_file_date(Path("AMPLOG_2026-11-25 00-00-00.log")) == date(2026, 11, 25)`
- `_file_date(Path("AMPLOG_2026-11-25_00-00-00.log.gz")) == date(2026, 11, 25)`
- `_file_date(Path("2024-06-10-1.log.gz")) == date(2024, 6, 10)`
- On `sample-logs`: `len({e.ts.date() for e in events}) == 17`, min
  `2026-11-08`, max `2026-11-29`.
- `/api/status` returns `date_min=2026-11-08`, `date_max=2026-11-29`.

---

### P0-2 · Rotated/overlapping files produce duplicate events

**Where:** `backend/parse/parser.py:211-313` (`parse_logs`)

**Problem:** AMP writes overlapping files around restarts (e.g.
`AMPLOG_2026-11-08 02-47-14.log` and `...02-47-17.log`). The same line is parsed
twice, inflating chat rankings, KPIs and the raw event list. 219 exact
duplicates measured.

**Implement**

1. Dedupe while appending to `events`, keyed by
   `(ts, type, player, message, level)`. Keep the first occurrence and count
   duplicates in a local `dup_count`.
2. Return/expose the count: add `"duplicate_events"` to `_state` (see P2-4) and
   to `/api/status` so it is visible, and add a warning
   (`f"{dup_count} eventos duplicados ignorados"`).
3. Apply the same dedupe to `startups` (same file + batch + start_ts) if
   duplicated boots appear after the fix.

**Acceptance**

- On `sample-logs`: `len(events) == 1850` (2,069 − 219) with 0 exact duplicates
  remaining (verify with a set).
- `/api/status` shows `duplicate_events > 0` for these logs.
- Chat message count drops by the duplicated chat lines (compare
  `/api/chat?limit=1` before/after).

---

## P1 — metrics still wrong after P0

### P1-1 · Open sessions are counted until wall clock (`datetime.now()`)

**Where:** `backend/main.py:200` (`sess_end = sess.end or datetime.now()`)

**Problem:** a log that ends with a player still online (crash, server killed)
counts that session up to *now*, even if the log is a week old. The container
runs in UTC while log timestamps are local, adding another offset error.

**Implement**

1. Compute `last_event_ts = max(e.ts for e in events)` once per refresh and use
   it as the cap for open sessions instead of `datetime.now()`.
2. Mark those minutes in the response (already `open_ended: true`) and add a
   note in the UI hint when `open_ended` sessions were capped.
3. Optionally set `TZ` in `docker-compose.yml` (`TZ=${TZ:-America/Sao_Paulo}`)
   and document that log timestamps are assumed to be in the container TZ.

**Acceptance**

- Playtime for `sample-logs` with `start=end=null` is stable across runs
  (no growth between two calls 1 minute apart).
- No session end is later than the newest parsed event.

---

### P1-2 · Cross-midnight mispairing is silently swallowed

**Where:** `backend/parse/parser.py:333-356` (`compute_sessions`),
`backend/main.py:205-206` (clipping)

**Problem:** when a `leave` is ordered before its `join` (possible when dates are
wrong, and after P0-1 fixed still possible with out-of-order files), the leave is
dropped and the join stays open; negative spans are clamped to 0 and disappear
without a trace.

**Implement**

1. After P0-1, assert the invariant in `compute_sessions`: if `end < start`,
   skip the session and increment a counter.
2. Return that counter (or log a warning) and surface it in `/api/status` as
   `parser_warnings`.
3. In `/api/playtime`, do not silently `max(0, ...)` a negative span — only
   clamp after the warning is recorded.

**Acceptance**

- On `sample-logs`: zero sessions with `end < start`, and
  `/api/status.parser_warnings` contains no session warnings.
- Total playtime ≈ 175 h (tolerance ±5% after dedupe).

---

### P1-3 · Frontend "hoje / 7 dias / 30 dias" uses UTC dates

**Where:** `frontend/app.js:37-45` (`todayStr`, `daysAgoStr`)

**Problem:** `toISOString().slice(0, 10)` returns the UTC day. In UTC-3 (Brazil),
after 21:00 local the "hoje" chip points to tomorrow, and the 7/30-day windows
shift by one day.

**Implement**

```js
function localDateStr(d) {
  const p = (n) => String(n).padStart(2, "0");
  return `${d.getFullYear()}-${p(d.getMonth() + 1)}-${p(d.getDate())}`;
}
```

Use it in both helpers (and anywhere else a date is derived for the API).

**Acceptance**

- With the browser/OS in `America/Sao_Paulo` at 22:30, clicking "hoje" fills
  `#startDate`/`#endDate` with the **local** date.
- Manual check via devtools: `new Date("2026-11-29T22:30:00-03:00")` → chip value
  `2026-11-29`.

---

## P2 — robustness / ops

### P2-1 · `init()` and the refresh button die on the first failed request

**Where:** `frontend/app.js:630-658`, `:638-652`

**Problem:** `await loadPlayers()` has no `catch`; if `/api/players` fails, KPIs
and the first tab never render and the page stays blank with no message. The
refresh handler has `finally` but no `catch`.

**Implement**

1. Wrap boot in `try/catch`, render an error banner (reuse `#warningsBox`) and
   still call `renderActiveTab()`.
2. Run `loadStatus`, `loadPlayers`, `loadKpis` with `Promise.allSettled` and
   report which one failed.
3. In the refresh handler, catch errors, show the message and restore the
   button state.

**Acceptance**

- With the backend stopped, the page shows an explicit error and the tabs remain
  clickable (each tab shows its own error state).
- With `/api/players` mocked to 500, KPIs still render.

---

### P2-2 · Render races: a slow response can overwrite a newer one

**Where:** `frontend/app.js:289-315` (`applyFilters` → `renderActiveTab`)

**Problem:** every checkbox/date change fires a fetch with no cancellation;
responses can arrive out of order.

**Implement**

1. Keep an `AbortController` per render; abort the previous one before starting
   a new one (`api()` must pass `signal`).
2. Ignore `AbortError` in the error handler.
3. Debounce filter changes by ~200 ms.

**Acceptance**

- Rapidly toggling 3 players never leaves stale numbers in the KPI row.
- No `Uncaught (in promise)` in the console.

---

### P2-3 · `links.json` is written non-atomically and without a lock

**Where:** `backend/main.py:312-349`

**Problem:** read-modify-write from sync endpoints (threadpool) can lose links on
concurrent POSTs; `write_text` can truncate the file on a crash mid-write.

**Implement**

1. Module-level `threading.Lock` around `_load_links`/`_save_links` +
   `add_link`/`delete_link`.
2. Atomic write: write to `links.json.tmp` in the same dir then `os.replace`.
3. Validate `url` starts with `http://` or `https://`; otherwise `400`
   (prevents `javascript:` hrefs rendered by the UI).
4. Cap title/url length (e.g. 200/2000) and return 400 on overflow.

**Acceptance**

- 20 parallel POSTs to `/api/links` → 20 links, file valid JSON.
- `POST /api/links {"url": "javascript:alert(1)"}` → 400.

---

### P2-4 · Inconsistent state snapshots between refreshes and readers

**Where:** `backend/main.py:75-92` vs readers at `:121-168`, `:272`

**Problem:** `_refresh` updates `events`, `startups`, `warnings`, `files` one by
one; readers do not take the lock, so a request can mix old startups with new
events.

**Implement**

1. Build one immutable snapshot dict inside `_refresh` and assign it in a single
   statement (`_state = snapshot`) under the lock.
2. Readers grab `state = _state` once at the top of the request and use only
   that reference.

**Acceptance**

- No partial-state behavior under a load test: run `/api/refresh` in a loop while
  hitting `/api/status`; `total_events` and `date_max` always agree.

---

### P2-5 · Unbounded/invalid `limit`

**Where:** `backend/main.py:176,229,255`

**Problem:** `Query(500, le=5000)` allows negative values (`limit=-1`).

**Implement:** `Query(500, ge=1, le=5000)` on all three endpoints.

**Acceptance:** `/api/events?limit=-1` → 422.

---

### P2-6 · Deprecated startup hook and `print()` logging

**Where:** `backend/main.py:95-99`, `:52`

**Implement:** replace `@app.on_event("startup")` with a `lifespan` context
manager; use `logging.getLogger("mc-log-dashboard")` and log the resolved
`LOGS_DIR`/`DATA_DIR` once. Keep output visible in `docker compose logs`.

**Acceptance:** no `DeprecationWarning` on startup; `docker compose logs` shows
the resolved dirs.

---

### P2-7 · Container hardening / healthcheck

**Where:** `Dockerfile`, `docker-compose.yml`

**Implement**

1. Add a `HEALTHCHECK` using Python (slim has no curl):
   `CMD python -c "import urllib.request,sys; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8000/api/status', timeout=3).status==200 else 1)"`.
2. Run as non-root (`useradd -r app && USER app`), ensuring `/app/data` is
   writable (chown in the image; the host bind mount must be writable by the
   same UID or keep `user: "${UID:-1000}"` in compose — document the tradeoff).
3. Keep `restart: unless-stopped`; add `init: true`.

**Acceptance:** `docker compose ps` shows `(healthy)`; `docker compose exec mc-log-dashboard id -u` ≠ 0; links POST still persists to `data/links.json`.

---

## P3 — tests, hygiene, docs, polish

### P3-1 · Add the missing test suite (highest long-term value)

**Where:** new `tests/`, new `requirements-dev.txt` (`pytest`, `httpx`)

**Implement** parser tests with **synthetic fixtures built in `tmp_path`** (never
real logs — privacy):

1. AMP filename with space and with underscore, plain and `.gz`.
2. Vanilla `[14:02:11] [Server thread/INFO]: <Player> hi`.
3. AMP chat retransmission `[Core:sh170 Chat/21] : Player: hi`.
4. Same line in two overlapping files → parsed once.
5. File crossing midnight → dates split correctly.
6. Boot success (`Starting…` + `Done (12.3s)`) and boot failure (file ends).
7. `compute_sessions`: join/leave, duplicate join, leave without join,
   open-ended, `end < start` never returned.

API tests with `TestClient`, `MC_LOGS_DIR`/`MC_DATA_DIR` pointing at `tmp_path`
(reload module or use a factory):

8. `/api/status` dates span the fixture range.
9. `/api/playtime` totals match expected minutes.
10. `/api/links` POST/DELETE + invalid URL → 400.

**Acceptance:** `pytest -q` green with ≥ 15 test cases, no network, no real logs,
runtime < 5 s.

---

### P3-2 · Git hygiene

**Problem:** 8 `__pycache__/*.pyc` files are tracked; `data/links.json` is
tracked despite `data/` being ignored; `sample-logs/` is only ignored because of
`*.log`.

**Implement**

```bash
git rm -r --cached backend/__pycache__ backend/parse/__pycache__ data/links.json
```

Add to `.gitignore`: `sample-logs/`, `data/`, and keep `!data/.gitkeep` if you
want the folder to exist. Commit the `.gitignore` fix together.

**Acceptance:** `git ls-files | grep -E "pycache|links.json|\.log$"` is empty.

---

### P3-3 · Dead code

- `frontend/app.js:63` `escapeHtml` is never used → remove (the UI builds DOM
  with `textContent`, which is already safe).
- `frontend/index.html:85` `<template id="tpl-empty">` is never used →
  remove, or make `emptyState()` clone it instead of building nodes.

**Acceptance:** no unused symbols (`grep -rn "escapeHtml\|tpl-empty"` empty);
`/assets/app.js` still 200.

---

### P3-4 · Docs drift

- `README.md:125` says `backend/parser.py`; the file is
  `backend/parse/parser.py`.
- `README.md:89` says "dois arquivos de exemplo"; `sample-logs/` has 32.
- Add to "Limitações": dates come from the filename (or mtime for
  `latest.log`); timestamps are interpreted as container-local time (see P1-1);
  overlapping rotated files are deduped.
- Add a "Desenvolvimento" section with `pytest -q`.

**Acceptance:** structure tree matches the real tree; all referenced paths exist.

---

### P3-5 · Security posture (LAN tool, keep it simple)

- CORS: replace `allow_origins=["*"]` (`backend/main.py:59`) with
  `MC_ALLOWED_ORIGINS` env (default `http://localhost:<port>` or `*` only when
  explicitly set), and document that the app has **no authentication**.
- Link URL scheme validation is covered in P2-3.
- Do not serve `/assets/index.html` (minor): mount static files with
  `html=False` or restrict to `style.css`/`app.js`.

**Acceptance:** README has a "Segurança" note; `POST /api/links` rejects
non-http(s); cross-origin POST blocked unless the env var allows it.

---

### P3-6 · UI/a11y polish

- Events tab shows raw ids (`chat`, `join`, …) at `app.js:555`; map through
  `TYPES` labels for consistency with the rest of the UI.
- Dropdowns: add `aria-expanded`/`aria-controls`, close on `Escape`, and
  associate `<label>` with its control in `index.html:44-54`.
- Google Fonts require internet; add a system-font fallback stack in
  `style.css:1-30` (or self-host) so the dashboard looks right on an offline
  server.

**Acceptance:** keyboard-only user can open/close both dropdowns; page renders
with network disabled.

---

## Suggested commit sequence

1. `fix(parser): recognize AMP filenames with space + dedupe overlapping logs`
2. `fix(playtime): cap open sessions at last event instead of now`
3. `fix(web): local dates, resilient boot, request cancellation`
4. `fix(api): atomic links, snapshot state, input validation`
5. `chore(docker): healthcheck + non-root`
6. `test: parser and API suites with synthetic fixtures`
7. `chore: gitignore/pycache cleanup + docs`

## Definition of done

- [ ] `/api/status` on `sample-logs`: 17 distinct days, `2026-11-08`..`2026-11-29`
- [ ] `duplicate_events` reported and events count == 1,850
- [ ] total playtime ≈ 175 h (stable across calls)
- [ ] no session with `end < start`
- [ ] local run and Docker both read `sample-logs/`
- [ ] `docker compose ps` shows `(healthy)`, random host port serves `/`
- [ ] `pytest -q` green
- [ ] no `__pycache__`, `links.json` or `*.log` tracked in git
- [ ] README paths/limitations updated

## Out of scope (do not do in this patch)

Authentication/users, database, incremental/tail parsing, WebSockets/live
updates, pagination UI, i18n framework, frontend build step, replacing vanilla JS
with a framework.
