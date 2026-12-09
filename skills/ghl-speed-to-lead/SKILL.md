---
name: ghl-speed-to-lead
description: Setter speed-to-lead audit for GoHighLevel. For one pipeline, checks whether each new lead got a call from the team (yes/no) and how many minutes passed from opportunity creation to the first outbound call. Reports % called within 5 minutes, % never called and the median time to first call, as an HTML report. Use when the user says "speed to lead", "speed to lead audit", "are my setters calling leads", "how fast are leads getting called", "/ghl-speed-to-lead", or shares a GHL Private Integration Token and asks about call response times.
user_invocable: true
argument-hint: "[pipeline name] [days]"
allowed-tools:
  - Bash(python3 *)
  - Bash(open *)
---

# GHL Speed to Lead

Everything runs through `scripts/stl.py` in this skill's base directory (Python 3.9+, stdlib only, nothing to install). Below, `STL` means `python3 <this skill's base directory>/scripts/stl.py`.

## 1. Credentials (first run only)

Run `STL pipelines`.
- If it lists pipelines, go to step 2.
- If it says "No token", ask the user for their GoHighLevel **Private Integration Token**. Tell them how to make one:
  1. In GHL, go to Settings → Private Integrations → Create new integration.
  2. Give it these read-only scopes: `opportunities.readonly`, `conversations.readonly`, `conversations/message.readonly`, `contacts.readonly`, `users.readonly`, `locations.readonly`.
  3. Copy the token and paste it here.

  When they paste it, save it without echoing it back:
  ```
  printf '%s\n' '<TOKEN>' | STL setup
  ```
  Setup auto-detects the location, saves `~/.config/ghl-speed-to-lead/config.json` (mode 600) and lists the pipelines. Never repeat the token in your replies.
  - If you'd rather keep the token out of the chat, the user can type `! python3 <base dir>/scripts/stl.py setup` themselves, which uses a hidden prompt.
- HTTP 401/403 means a scope is missing. Show the scope list again.
- "Could not detect your location ID" means the account has no opportunities yet. Ask for the Location ID (Settings → Business Profile) and rerun with `GHL_LOCATION_ID=<id>`.

## 2. Pick the pipeline

Show the pipeline names and ask which one the new opt-in leads land in, unless the user already said. Partial names work.

## 3. Run

```
STL run --pipeline "<name or id>" --days 7 --tz <IANA zone, e.g. America/New_York>
```
Defaults are 7 days, a 5-minute target and New York time. Use the user's zone if known. It takes about 1 s per lead and prints a JSON summary that includes `report_html`.

## 4. Deliver

- If a `claude-artifacts` publish tool is available, publish `report_html` as `index.html` with the title `Speed to Lead: <pipeline>` and icon `chart`, then give the link. It starts private.
- Otherwise run `open <report_html>` (macOS) or give the user the path.

Then answer in 3 lines, in this order:
1. % called within 5 minutes (X of N leads)
2. % never called
3. Median time to first call, for the leads that got one

## Rules behind the numbers

- **Called = yes** when a team member placed an outbound call to the lead from GHL, answered or not. This includes manual calls, the power dialer and workflow Call steps (GHL logs those as source `workflow` with a user attached). Texts don't count. Automated calls with no user attached don't count.
- **Time to call** runs from the opportunity's creation to that first call. The clock runs 24/7. Leads that came in after hours (before 9 AM, after 7 PM or on a weekend) are flagged, and the report can hide them.
- Calls made outside GHL (personal cell phone, an unsynced dialer) are invisible and show as "No". If nearly every lead shows No, ask whether the team dials inside GHL before drawing conclusions.

`STL selftest` checks the logic offline.
