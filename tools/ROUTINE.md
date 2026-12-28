# Scheduled scrapes, mail check and dashboard

How the background parts work. Everything here is optional: every step also works by typing
the command into Claude Code.

## The dashboard

```bash
python3 tools/serve_dashboard.py       # opens http://127.0.0.1:8765/Jobs.html
bash tools/install_dashboard_service.sh   # macOS: start it at every login
bash tools/install_dashboard_service.sh --remove
```

The page rebuilds itself when it is opened and the tracker, `todos.json` or the finds are
newer, or when it is from yesterday. That costs no tokens. The server listens on 127.0.0.1
only and needs macOS or Linux.

## Scheduled scrape

`tools/scrape_routine.sh` runs `/scrape` without a terminal and rebuilds the dashboard.

First check that a background run works. This costs almost nothing:

```bash
bash tools/scrape_routine.sh --test
```

**macOS:** set days, time and rhythm on the dashboard (Log, tile "Schedule"), for the main
and the summer track separately. Or in the terminal:

```bash
python3 tools/scrape_schedule.py show
python3 tools/scrape_schedule.py set main   --days 1,4 --time 08:07          # Mon + Thu
python3 tools/scrape_schedule.py set summer --days 0 --time 19:30 --every 2  # Sun, every 2 weeks
python3 tools/scrape_schedule.py set summer --days 0 --time 19:30 --off      # off, times kept
```

`0` is Sunday, `6` is Saturday. This writes `~/Library/LaunchAgents/jobsearch.scrape.plist`
(and `jobsearch.scrape.summer.plist`) and loads it.

**Linux:** add a cron line, for example Monday and Thursday at 08:07:

```
7 8 * * 1,4  /bin/bash /path/to/repo/tools/scrape_routine.sh
```

Good to know:

- **Both tracks at the same time:** the second waits (`logs/scrape-routine.lock`).
- **"Every 2 weeks"** means even calendar weeks. The job starts weekly and stops itself in
  the odd ones.
- **A sleeping computer does not search.** macOS catches up after waking; a computer that is
  switched off does not. On battery, a run can take much longer.
- **Do not reload the job right after starting it.** `launchctl kickstart` returns before the
  run has begun, and a `bootout` directly after it kills the run.
- **Every run costs tokens.** One is a full `/scrape`. Switch the schedule off once you have a
  job.

What came of it: the Log on the dashboard, or `tail -n 40 logs/scrape.log`.

## Mail check

The button "Mail check" starts `tools/smart_update.sh` (Shift-click: more thorough). It needs
the Gmail connector in your claude.ai account; Google Calendar is optional.

- It reads job-related mail since the last run and the next 14 days of your calendar,
  **read-only**.
- It writes your to-dos (`todos.json`) itself: replies you owe, deadlines, confirmed
  appointments, things that are done.
- It only **proposes** changes to the tracker. The dashboard shows each proposal: **Accept**
  records it, **Discuss** continues the run in a terminal. `/gmail-sync` works as well. Offers
  are never recorded with one click.

```bash
bash tools/smart_update.sh --test                 # only checks login and Gmail
python3 tools/smart_update_log.py list            # runs and what they changed
python3 tools/smart_update_log.py undo <run>      # back to the state before that run
tail -n 40 logs/smart-update.log
```

The change log is made by comparing the files before and after the run, not from what the
model says about itself. `Mail-Check.html` shows every run in detail.

## Permissions

The background runs get an explicit list of tools and nothing else: the job-board programs,
the state tools under `tools/`, reading, web search. The mail check has no shell at all and
may write exactly three files. Neither can send mail or create calendar entries, and neither
runs with permission checks switched off. Postings and emails are foreign text; with these
limits a crafted one can do little.

If you add a job board with `/add-portal` that needs another command, add it to
`--allowedTools` in `tools/scrape_routine.sh`, otherwise it stays silent in the background run.

## Files

| File | Purpose |
|---|---|
| `tools/scrape_routine.sh`, `tools/scrape_schedule.py` | the run and its schedule |
| `tools/smart_update.sh`, `tools/smart_update_log.py` | the mail check, change log, undo |
| `.claude/skills/smart-update/SKILL.md` | what Claude does and does not do in the mail check |
| `tools/serve_dashboard.py`, `tools/build_dashboard.py` | server and page builder |
| `tools/agent_job.py` | what the buttons on the dashboard run |
| `logs/` | logs, gitignored |
