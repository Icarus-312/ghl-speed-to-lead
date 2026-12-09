#!/usr/bin/env python3
"""GHL speed-to-lead: minutes from opportunity created to the setter's first outbound call.

Stdlib only. Subcommands:
  setup                         save Private Integration Token (location auto-detected, chmod 600)
  pipelines                     list pipelines in the location
  run --pipeline X [--days 7]   build report.json + report.html
  selftest                      offline checks of the metric logic
"""
import argparse
import getpass
import html
import json
import os
import statistics
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

API = "https://services.leadconnectorhq.com"
VERSION = "2021-07-28"
CONFIG = Path(os.environ.get("GHL_STL_CONFIG", Path.home() / ".config/ghl-speed-to-lead/config.json"))
OUT_ROOT = Path(os.environ.get("GHL_STL_OUT", Path.home() / "ghl-speed-to-lead/reports"))
TEMPLATE = Path(__file__).resolve().parent.parent / "assets" / "report.html"
AUTOMATED_SOURCES = {"workflow", "campaign", "bulk_actions"}
SLEEP = 0.15  # GHL allows ~100 requests / 10 s per location
WORK_START, WORK_END = 9, 19  # after-hours flag only, the clock always runs


class GHLError(Exception):
    pass


# ── credentials ──────────────────────────────────────────────────────────────

def location_from(body):
    """locationId from an /opportunities/search response, or None."""
    return next((o.get("locationId") for o in (body or {}).get("opportunities", []) if o.get("locationId")), None)


def resolve_location(token):
    """A Private Integration Token belongs to one sub-account; read its ID off any opportunity."""
    loc = location_from(get("/opportunities/search", {"limit": 1}, token))
    if not loc:
        sys.exit("Could not detect your location ID (no opportunities yet). "
                 "Set GHL_LOCATION_ID (Settings > Business Profile) and retry.")
    return loc


def save_config(token, loc):
    CONFIG.parent.mkdir(parents=True, exist_ok=True)
    os.chmod(CONFIG.parent, 0o700)
    fd = os.open(CONFIG, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        json.dump({"token": token, "location_id": loc}, f)


def load_creds():
    token, loc = os.environ.get("GHL_PIT"), os.environ.get("GHL_LOCATION_ID")
    if CONFIG.exists():
        c = json.loads(CONFIG.read_text())
        if not token or token == c.get("token"):
            token, loc = c.get("token"), loc or c.get("location_id")
    if not token:
        sys.exit("No token. Run: python3 stl.py setup  (or set GHL_PIT)")
    return token.strip(), (loc or resolve_location(token.strip())).strip()


def cmd_setup(_):
    token = (sys.stdin.readline() if not sys.stdin.isatty()
             else getpass.getpass("GHL Private Integration Token (hidden): ")).strip()
    if not token:
        sys.exit("Token is required.")
    loc = os.environ.get("GHL_LOCATION_ID") or resolve_location(token)
    save_config(token, loc)
    print(f"Saved to {CONFIG} (mode 600). Location detected. Pipelines:")
    cmd_pipelines(None)


# ── HTTP ─────────────────────────────────────────────────────────────────────

def get(path, params, token, tolerate=()):
    url = f"{API}{path}?{urllib.parse.urlencode(params)}"
    req = urllib.request.Request(url, headers={
        "Authorization": f"Bearer {token}", "Version": VERSION,
        "Accept": "application/json", "User-Agent": "ghl-speed-to-lead/1.0"})
    for attempt in range(4):
        try:
            with urllib.request.urlopen(req, timeout=30) as r:
                return json.loads(r.read())
        except urllib.error.HTTPError as e:
            body = e.read().decode(errors="replace")[:200]
            if e.code == 429 and attempt < 3:
                time.sleep(2 ** attempt)
                continue
            if any(t in body for t in tolerate):
                return None
            hint = " (token missing a scope? see README)" if e.code in (401, 403) else ""
            raise GHLError(f"{path} HTTP {e.code}{hint}: {body}") from None
    raise GHLError(f"{path}: rate limited")


def fetch_pipelines(token, loc):
    return get("/opportunities/pipelines", {"locationId": loc}, token).get("pipelines", [])


def fetch_opportunities(token, loc, pipeline_id, since):
    """Opportunities in the pipeline created at/after `since` (newest first from the API)."""
    out, params = [], {"location_id": loc, "pipeline_id": pipeline_id, "limit": 100}
    for _ in range(100):
        body = get("/opportunities/search", params, token)
        batch = body.get("opportunities", [])
        out.extend(batch)
        oldest = min((created_of(o) for o in batch if created_of(o)), default=None)
        if len(batch) < 100 or (oldest and parse(oldest) < since):
            break
        meta = body.get("meta") or {}
        params = {**params, "startAfter": meta.get("startAfter"), "startAfterId": meta.get("startAfterId")}
        time.sleep(SLEEP)
    return [o for o in out if created_of(o) and parse(created_of(o)) >= since]


def fetch_messages(token, loc, contact_id):
    convs = get("/conversations/search", {"locationId": loc, "contactId": contact_id, "limit": 10},
                token, tolerate=("CONVERSATIONS_CONTACT_NOT_FOUND",))
    msgs = []
    for conv in (convs or {}).get("conversations", []):
        params = {"limit": 100}
        for _ in range(5):  # ponytail: 500 msgs/conversation cap, plenty for a new lead
            body = get(f"/conversations/{conv['id']}/messages", params, token)
            page = (body.get("messages") or {})
            msgs.extend(page.get("messages") or [])
            if not page.get("nextPage"):
                break
            params = {"limit": 100, "lastMessageId": page.get("lastMessageId")}
        time.sleep(SLEEP)
    return msgs


_users = {}


def user_name(token, uid):
    if uid and uid not in _users:
        try:
            _users[uid] = (get(f"/users/{uid}", {}, token) or {}).get("name")
        except GHLError:
            _users[uid] = None
    return _users.get(uid) or ("Unassigned" if not uid else "Unknown user")


# ── metric logic (pure, covered by selftest) ─────────────────────────────────

def parse(ts):
    return datetime.fromisoformat(ts.replace("Z", "+00:00"))


def created_of(o):
    return o.get("createdAt") or o.get("dateAdded")


def first_dial(messages, created):
    """Earliest human outbound call at/after `created`, or None.

    Workflow-sourced calls count when a user is attached: GHL's workflow Call step and
    power dialer ring the setter's phone, then bridge to the lead, and log source=workflow."""
    calls = [m for m in messages
             if m.get("messageType") == "TYPE_CALL" and m.get("direction") == "outbound"
             and (m.get("userId") or (m.get("source") or "") not in AUTOMATED_SOURCES)
             and m.get("dateAdded") and parse(m["dateAdded"]) >= created]
    return min(calls, key=lambda m: parse(m["dateAdded"]), default=None)


def after_hours(created, tz):
    local = created.astimezone(tz)
    return local.weekday() >= 5 or not (WORK_START <= local.hour < WORK_END)


def score(opp, messages, now, tz, target):
    created = parse(created_of(opp))
    dial = first_dial(messages, created)
    end = parse(dial["dateAdded"]) if dial else now
    minutes = round((end - created).total_seconds() / 60, 1)
    return {
        "name": opp.get("name") or (opp.get("contact") or {}).get("name") or "(no name)",
        "created": created.isoformat(),
        "first_dial": dial["dateAdded"] if dial else None,
        "minutes": minutes,
        "called": bool(dial),
        "on_time": bool(dial) and minutes <= target,
        "after_hours": after_hours(created, tz),
        "user_id": (dial or {}).get("userId") or opp.get("assignedTo"),
    }


def summarize(rows, target):
    called = [r["minutes"] for r in rows if r["called"]]
    n = len(rows)
    pct = lambda k: round(100 * k / n) if n else 0
    return {
        "leads": n,
        "median_min": round(statistics.median(called), 1) if called else None,
        "on_time": sum(r["on_time"] for r in rows),
        "on_time_pct": pct(sum(r["on_time"] for r in rows)),
        "never": n - len(called),
        "never_pct": pct(n - len(called)),
        "target_min": target,
    }


# ── commands ─────────────────────────────────────────────────────────────────

def cmd_pipelines(_):
    token, loc = load_creds()
    for p in fetch_pipelines(token, loc):
        print(f"{p['id']}  {p['name']}  ({len(p.get('stages', []))} stages)")


def cmd_run(a):
    token, loc = load_creds()
    tz = ZoneInfo(a.tz)
    pipes = fetch_pipelines(token, loc)
    pipe = next((p for p in pipes if a.pipeline in (p["id"], p["name"])), None) or \
        next((p for p in pipes if a.pipeline.lower() in p["name"].lower()), None)
    if not pipe:
        sys.exit(f"Pipeline '{a.pipeline}' not found. Run: python3 stl.py pipelines")
    now = datetime.now(timezone.utc)
    opps = fetch_opportunities(token, loc, pipe["id"], now - timedelta(days=a.days))
    print(f"{len(opps)} opportunities in '{pipe['name']}' over the last {a.days} days", file=sys.stderr)
    rows = []
    for i, o in enumerate(opps, 1):
        msgs = fetch_messages(token, loc, o["contactId"]) if o.get("contactId") else []
        rows.append(score(o, msgs, now, tz, a.target_min))
        print(f"  {i}/{len(opps)}", end="\r", file=sys.stderr)
    for r in rows:
        r["setter"] = user_name(token, r.pop("user_id"))
    rows.sort(key=lambda r: r["created"], reverse=True)

    setters = {}
    for r in rows:
        setters.setdefault(r["setter"], []).append(r)
    report = {
        "pipeline": pipe["name"], "days": a.days, "tz": a.tz,
        "generated": now.astimezone(tz).strftime("%Y-%m-%d %H:%M %Z"),
        "summary": summarize(rows, a.target_min),
        "setters": sorted(({"setter": s, **summarize(rs, a.target_min)} for s, rs in setters.items()),
                          key=lambda s: -s["leads"]),
        "leads": rows,
    }
    out = OUT_ROOT / now.astimezone(tz).strftime("%Y-%m-%d_%H%M")
    out.mkdir(parents=True, exist_ok=True)
    (out / "report.json").write_text(json.dumps(report, indent=2))
    data = json.dumps(report).replace("</", "<\\/")  # keep names from closing the script tag
    page = TEMPLATE.read_text().replace("/*DATA*/null", data) \
        .replace("{{TITLE}}", html.escape(f"Speed to Lead: {pipe['name']}"))
    (out / "report.html").write_text(page)
    s = report["summary"]
    print(json.dumps({"report_html": str(out / "report.html"), **s}, indent=2))


def cmd_selftest(_):
    tz = ZoneInfo("America/New_York")
    now = parse("2026-12-07T20:00:00Z")
    opp = {"name": "Test Lead", "createdAt": "2026-12-07T15:00:00Z", "contactId": "c1"}
    msgs = [
        {"messageType": "TYPE_SMS", "direction": "outbound", "source": "workflow", "dateAdded": "2026-12-07T15:00:01Z"},
        {"messageType": "TYPE_CALL", "direction": "outbound", "source": "workflow", "dateAdded": "2026-12-07T15:00:30Z"},  # no user: robo
        {"messageType": "TYPE_CALL", "direction": "outbound", "source": "workflow", "dateAdded": "2026-12-07T15:05:30Z", "userId": "u3"},  # dialer, after u1
        {"messageType": "TYPE_CALL", "direction": "inbound", "dateAdded": "2026-12-07T15:01:00Z"},
        {"messageType": "TYPE_CALL", "direction": "outbound", "dateAdded": "2026-12-07T14:00:00Z", "userId": "old"},
        {"messageType": "TYPE_CALL", "direction": "outbound", "source": "app", "dateAdded": "2026-12-07T15:07:30Z", "userId": "u2"},
        {"messageType": "TYPE_CALL", "direction": "outbound", "dateAdded": "2026-12-07T15:04:00Z", "userId": "u1"},
    ]
    r = score(opp, msgs, now, tz, 5)
    assert r["called"] and r["minutes"] == 4.0 and r["on_time"] and r["user_id"] == "u1", r
    assert not r["after_hours"], "10:00 ET Monday is business hours"
    r2 = score(opp, msgs[:2] + msgs[3:4], now, tz, 5)  # only automated/inbound: never called
    assert not r2["called"] and r2["minutes"] == 300.0 and not r2["on_time"], r2
    late = score({**opp, "createdAt": "2026-12-06T02:00:00Z"}, [], now, tz, 5)  # Sat 21:00 ET
    assert late["after_hours"]
    dialer = score(opp, msgs[2:3], now, tz, 5)  # workflow call with a user = human dial
    assert dialer["called"] and dialer["minutes"] == 5.5 and not dialer["on_time"] and dialer["user_id"] == "u3", dialer
    s = summarize([r, r2], 5)
    assert s == {"leads": 2, "median_min": 4.0, "on_time": 1, "on_time_pct": 50,
                 "never": 1, "never_pct": 50, "target_min": 5}, s
    assert location_from({"opportunities": [{"id": "o"}, {"locationId": "LOC1"}]}) == "LOC1"
    assert location_from({"opportunities": []}) is None
    assert "/*DATA*/null" in TEMPLATE.read_text(), "template placeholder missing"
    print("selftest ok")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("setup").set_defaults(fn=cmd_setup)
    sub.add_parser("pipelines").set_defaults(fn=cmd_pipelines)
    sub.add_parser("selftest").set_defaults(fn=cmd_selftest)
    r = sub.add_parser("run")
    r.add_argument("--pipeline", required=True, help="pipeline id, exact name, or part of the name")
    r.add_argument("--days", type=int, default=7)
    r.add_argument("--tz", default="America/New_York", help="IANA zone for display + after-hours flag")
    r.add_argument("--target-min", type=float, default=5)
    r.set_defaults(fn=cmd_run)
    a = ap.parse_args()
    try:
        a.fn(a)
    except GHLError as e:
        sys.exit(f"GHL error: {e}")


if __name__ == "__main__":
    main()
