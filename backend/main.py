from __future__ import annotations

import json
import os
import threading
from datetime import datetime, date, timedelta
from pathlib import Path
from typing import Optional

from fastapi import FastAPI, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

try:
    from backend.parse.parser import parse_logs_with_stats, compute_sessions, Event, StartupAttempt
except ModuleNotFoundError as exc:  # rodando de dentro da pasta backend/
    if exc.name != "backend":
        raise
    from parse.parser import parse_logs_with_stats, compute_sessions, Event, StartupAttempt

# ---------------------------------------------------------------------------
# Configuracao de caminhos (sobrescrevivel por variavel de ambiente,
# util para testes locais fora do container)
# ---------------------------------------------------------------------------
APP_DIR = Path(__file__).resolve().parent.parent


def _resolve_dir(env_var: str, container_path: str, local_path: Path) -> Path:
    """Resolve uma pasta de trabalho.

    1. Variavel de ambiente, se definida (tem prioridade total).
    2. Caminho do container (/app/...), se existir.
    3. Caminho local do repositorio, para rodar fora do Docker.
    """
    value = os.environ.get(env_var)
    if value:
        return Path(value).expanduser()
    container = Path(container_path)
    if container.exists():
        return container
    return local_path


LOGS_DIR = _resolve_dir("MC_LOGS_DIR", "/app/logs", APP_DIR / "sample-logs")
DATA_DIR = _resolve_dir("MC_DATA_DIR", "/app/data", APP_DIR / "data")
FRONTEND_DIR = APP_DIR / "frontend"
LINKS_FILE = DATA_DIR / "links.json"

try:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
except OSError as exc:
    # Nao derruba o app no import; o aviso aparece no /api/status.
    print(f"[aviso] nao foi possivel criar {DATA_DIR}: {exc}")

app = FastAPI(title="MC Log Dashboard")
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"], allow_methods=["*"], allow_headers=["*"],
)

# ---------------------------------------------------------------------------
# Estado em memoria (recarregado ao iniciar e via /api/refresh)
# ---------------------------------------------------------------------------
_lock = threading.Lock()
_state = {
    "events": [],         # list[Event]
    "startups": [],       # list[StartupAttempt]
    "warnings": [],       # list[str]
    "last_refresh": None, # datetime
    "files": [],          # list[str]
    "duplicate_events": 0,  # eventos repetidos descartados no ultimo parse
}


def _refresh():
    with _lock:
        if not LOGS_DIR.exists():
            _state["events"] = []
            _state["startups"] = []
            _state["warnings"] = [
                f"A pasta de logs {LOGS_DIR} nao foi encontrada. "
                "Confira o volume montado no docker-compose.yml."
            ]
            _state["files"] = []
            _state["duplicate_events"] = 0
            _state["last_refresh"] = datetime.now()
            return
        events, startups, warnings, stats = parse_logs_with_stats(LOGS_DIR)
        _state["events"] = events
        _state["startups"] = startups
        _state["warnings"] = warnings
        _state["files"] = sorted({e.source_file for e in events} | {s.file for s in startups})
        _state["duplicate_events"] = stats.get("duplicate_events", 0)
        _state["last_refresh"] = datetime.now()


@app.on_event("startup")
def _on_startup():
    print(f"[mc-log-dashboard] logs: {LOGS_DIR}")
    print(f"[mc-log-dashboard] dados: {DATA_DIR}")
    _refresh()


# ---------------------------------------------------------------------------
# Helpers de filtro
# ---------------------------------------------------------------------------

def _parse_date(value: Optional[str]) -> Optional[date]:
    if not value:
        return None
    try:
        return datetime.strptime(value, "%Y-%m-%d").date()
    except ValueError:
        raise HTTPException(400, f"Data invalida: {value!r}. Use o formato AAAA-MM-DD.")


def _split_csv(value: Optional[str]) -> Optional[set]:
    if not value:
        return None
    return {v.strip() for v in value.split(",") if v.strip()}


def _filter_events(
    start: Optional[date], end: Optional[date],
    types: Optional[set], players: Optional[set],
) -> list[Event]:
    players_lower = {p.lower() for p in players} if players else None
    out = []
    for e in _state["events"]:
        d = e.ts.date()
        if start and d < start:
            continue
        if end and d > end:
            continue
        if types and e.type not in types:
            continue
        if players_lower and (not e.player or e.player.lower() not in players_lower):
            continue
        out.append(e)
    return out


# ---------------------------------------------------------------------------
# Rotas da API
# ---------------------------------------------------------------------------

@app.get("/api/status")
def status():
    events = _state["events"]
    dates = [e.ts.date() for e in events]
    return {
        "files": _state["files"],
        "total_events": len(events),
        "date_min": min(dates).isoformat() if dates else None,
        "date_max": max(dates).isoformat() if dates else None,
        "last_refresh": _state["last_refresh"].isoformat() if _state["last_refresh"] else None,
        "parser_warnings": _state["warnings"],
        "duplicate_events": _state["duplicate_events"],
        "logs_dir": str(LOGS_DIR),
    }


@app.post("/api/refresh")
def refresh():
    _refresh()
    return status()


@app.get("/api/players")
def players():
    names = sorted({e.player for e in _state["events"] if e.player}, key=str.lower)
    return {"players": names}


@app.get("/api/events")
def events(
    start: Optional[str] = None, end: Optional[str] = None,
    types: Optional[str] = None, players: Optional[str] = None,
    limit: int = Query(500, le=5000), order: str = Query("desc", pattern="^(asc|desc)$"),
):
    s, e = _parse_date(start), _parse_date(end)
    filtered = _filter_events(s, e, _split_csv(types), _split_csv(players))
    filtered.sort(key=lambda ev: ev.ts, reverse=(order == "desc"))
    return {"count": len(filtered), "events": [ev.to_dict() for ev in filtered[:limit]]}


@app.get("/api/playtime")
def playtime(
    start: Optional[str] = None, end: Optional[str] = None,
    players: Optional[str] = None,
):
    s, e = _parse_date(start), _parse_date(end)
    join_leave = _filter_events(None, None, {"join", "leave"}, players and _split_csv(players))
    all_sessions = compute_sessions(join_leave)

    range_start = datetime.combine(s, datetime.min.time()) if s else None
    range_end = datetime.combine(e + timedelta(days=1), datetime.min.time()) if e else None

    totals: dict[str, float] = {}
    clipped_sessions = []
    for sess in all_sessions:
        sess_start = sess.start
        sess_end = sess.end or datetime.now()
        if range_start and sess_end <= range_start:
            continue
        if range_end and sess_start >= range_end:
            continue
        clip_start = max(sess_start, range_start) if range_start else sess_start
        clip_end = min(sess_end, range_end) if range_end else sess_end
        seconds = max(0.0, (clip_end - clip_start).total_seconds())
        totals[sess.player] = totals.get(sess.player, 0.0) + seconds
        clipped_sessions.append({
            "player": sess.player,
            "start": sess.start.isoformat(),
            "end": sess.end.isoformat() if sess.end else None,
            "open_ended": sess.open_ended,
            "minutes": round(seconds / 60, 1),
        })

    ranking = sorted(
        ({"player": p, "minutes": round(sec / 60, 1), "hours": round(sec / 3600, 2)}
         for p, sec in totals.items()),
        key=lambda r: r["minutes"], reverse=True,
    )
    clipped_sessions.sort(key=lambda r: r["start"], reverse=True)
    return {"ranking": ranking, "sessions": clipped_sessions}


@app.get("/api/chat")
def chat(
    start: Optional[str] = None, end: Optional[str] = None,
    players: Optional[str] = None, q: Optional[str] = None, limit: int = Query(1000, le=5000),
):
    s, e = _parse_date(start), _parse_date(end)
    msgs = _filter_events(s, e, {"chat"}, _split_csv(players))
    if q:
        ql = q.lower()
        msgs = [m for m in msgs if ql in m.extra.get("text", "").lower()]

    per_player: dict[str, int] = {}
    for m in msgs:
        per_player[m.player] = per_player.get(m.player, 0) + 1
    ranking = sorted(
        ({"player": p, "messages": c} for p, c in per_player.items()),
        key=lambda r: r["messages"], reverse=True,
    )
    msgs.sort(key=lambda ev: ev.ts, reverse=True)
    messages = [
        {"ts": m.ts.isoformat(), "player": m.player, "text": m.extra.get("text", "")}
        for m in msgs[:limit]
    ]
    return {"total_messages": len(msgs), "ranking": ranking, "messages": messages}


@app.get("/api/achievements")
def achievements(
    start: Optional[str] = None, end: Optional[str] = None,
    players: Optional[str] = None, limit: int = Query(1000, le=5000),
):
    s, e = _parse_date(start), _parse_date(end)
    evs = _filter_events(s, e, {"advancement"}, _split_csv(players))
    evs.sort(key=lambda ev: ev.ts, reverse=True)
    items = [
        {"ts": a.ts.isoformat(), "player": a.player,
         "kind": a.extra.get("kind"), "name": a.extra.get("name")}
        for a in evs[:limit]
    ]
    return {"count": len(evs), "achievements": items}


@app.get("/api/startups")
def startups(start: Optional[str] = None, end: Optional[str] = None, only_failed: bool = False):
    s, e = _parse_date(start), _parse_date(end)
    out = []
    for st in _state["startups"]:
        d = (st.start_ts or st.done_ts).date() if (st.start_ts or st.done_ts) else None
        if d is None:
            continue
        if s and d < s:
            continue
        if e and d > e:
            continue
        if only_failed and st.success:
            continue
        out.append(st)
    out.sort(key=lambda st: st.start_ts or datetime.min, reverse=True)
    failed = sum(1 for st in out if not st.success)
    return {
        "count": len(out), "failed_count": failed,
        "startups": [st.to_dict() for st in out],
    }


@app.get("/api/summary")
def summary(start: Optional[str] = None, end: Optional[str] = None, players: Optional[str] = None):
    pt = playtime(start=start, end=end, players=players)
    ch = chat(start=start, end=end, players=players, limit=1)
    ach = achievements(start=start, end=end, players=players, limit=1)
    s, e = _parse_date(start), _parse_date(end)
    err_events = _filter_events(s, e, {"error"}, _split_csv(players))
    active_players = {r["player"] for r in pt["ranking"]} | {r["player"] for r in ch["ranking"]}
    return {
        "total_playtime_hours": round(sum(r["hours"] for r in pt["ranking"]), 2),
        "active_players": len(active_players),
        "total_messages": ch["total_messages"],
        "total_achievements": ach["count"],
        "total_warnings_errors": len(err_events),
    }


# ---------------------------------------------------------------------------
# Links uteis (persistidos em /app/data/links.json)
# ---------------------------------------------------------------------------

def _load_links():
    if LINKS_FILE.exists():
        try:
            return json.loads(LINKS_FILE.read_text(encoding="utf-8"))
        except Exception:
            return []
    return []


def _save_links(links):
    LINKS_FILE.write_text(json.dumps(links, ensure_ascii=False, indent=2), encoding="utf-8")


@app.get("/api/links")
def get_links():
    return {"links": _load_links()}


@app.post("/api/links")
def add_link(payload: dict):
    title = (payload.get("title") or "").strip()
    url = (payload.get("url") or "").strip()
    if not title or not url:
        raise HTTPException(400, "Informe titulo e url.")
    links = _load_links()
    new_id = (max((l["id"] for l in links), default=0)) + 1
    links.append({"id": new_id, "title": title, "url": url})
    _save_links(links)
    return {"links": links}


@app.delete("/api/links/{link_id}")
def delete_link(link_id: int):
    links = [l for l in _load_links() if l["id"] != link_id]
    _save_links(links)
    return {"links": links}


# ---------------------------------------------------------------------------
# Frontend estatico
# ---------------------------------------------------------------------------
app.mount("/assets", StaticFiles(directory=FRONTEND_DIR), name="assets")


@app.get("/")
def index():
    return FileResponse(FRONTEND_DIR / "index.html")
