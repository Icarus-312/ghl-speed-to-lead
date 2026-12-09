# GHL Speed to Lead

A Claude Code plugin that audits your setters' speed to lead in GoHighLevel.

If you run ads into an opt-in call funnel, a lead that waits for a call goes cold, and you paid for it. For every new lead in a pipeline, this answers two questions:

1. **Was the lead called?** Yes or no.
2. **If yes, how long did it take?** Minutes from the opportunity being created to the first outbound call from your team.

The report puts these at the top:
- % of leads called within 5 minutes
- % never called
- median time to first call

Under them is a lead-by-lead table.

## Install (2 commands inside Claude Code)

```
/plugin marketplace add Icarus-312/ghl-speed-to-lead
/plugin install ghl-speed-to-lead@ghl-speed-to-lead
```

Then just say: **"run a speed to lead audit"**.

You need Claude Code and Python 3.9 or newer (already on every Mac). There is nothing else to install.

## The one thing you need: a GHL Private Integration Token

1. In your GHL sub-account, go to **Settings → Private Integrations → Create new integration**.
2. Turn on these scopes (all read-only):
   - `opportunities.readonly`
   - `conversations.readonly`
   - `conversations/message.readonly`
   - `contacts.readonly`
   - `users.readonly`
   - `locations.readonly`
3. Copy the token and paste it to Claude when it asks.

Your location ID is detected automatically. The token is saved on your computer only, at `~/.config/ghl-speed-to-lead/config.json` (readable only by you).

Prefer not to paste the token into the chat? Type this in Claude Code instead. It asks for the token with hidden input:
```
! python3 "$(ls -d ~/.claude/plugins/cache/ghl-speed-to-lead/ghl-speed-to-lead/*/ | tail -1)skills/ghl-speed-to-lead/scripts/stl.py" setup
```

## How it decides

| Question | Rule |
|---|---|
| Called? | Yes if a team member placed an outbound call from GHL, answered or not. This includes manual dials, the power dialer and workflow Call steps. Texts don't count. |
| Time to call | From the opportunity's creation time to that first call. |
| After hours | Leads that came in before 9 AM, after 7 PM or on a weekend are flagged. The clock still runs; you can hide them in the report. |

## Limits

- Calls made outside GHL (a personal cell phone, or a dialer that doesn't log back to GHL) can't be seen. Those leads show as "No".
- Each run takes about 1 second per lead because of GHL's rate limit.

## What this plugin can access

- **Reads** your GHL opportunities, contacts, conversations, users and pipelines through the token you give it. It never writes to GHL.
- **Writes** two things on your computer: the token file (`~/.config/ghl-speed-to-lead/config.json`) and the reports (`~/ghl-speed-to-lead/reports/`).
- **Sends data** only to the GoHighLevel API (`services.leadconnectorhq.com`). No analytics, no other servers.

## Command line (optional)

```bash
python3 skills/ghl-speed-to-lead/scripts/stl.py setup
python3 skills/ghl-speed-to-lead/scripts/stl.py pipelines
python3 skills/ghl-speed-to-lead/scripts/stl.py run --pipeline "Opt-In" --days 7 --tz America/Chicago
python3 skills/ghl-speed-to-lead/scripts/stl.py selftest
```

## License

MIT
