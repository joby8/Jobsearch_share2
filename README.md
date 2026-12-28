<p align="center">
  <img src="assets/mascot/pip_flight_loop.gif" alt="Pip, the courier bird" width="160">
</p>

# Jobsearch Kit

A job search that runs on your own computer, driven by [Claude Code](https://claude.com/claude-code).
You fill in your profile once. Claude then finds postings on job boards, scores them against
your profile, drafts a tailored CV and cover letter for the ones you pick, and keeps track of
every application until it is answered. A local dashboard shows the whole thing on one page.

It works for any field and any country: every personal detail is a placeholder until you run
`/setup`. LinkedIn and freehire work anywhere. The shipped regional job boards cover Denmark
and the Nordic countries and are off until `/setup` turns them on; `/add-portal` adds the
boards of your own country.

It is built on Mads Lorentzen's open-source framework
[ai-job-search](https://github.com/ai-job-search-dev/ai-job-search) (MIT) and adds what came
out of using it for a real job search.

> [!NOTE]
> Independent project, not affiliated with or endorsed by Anthropic. Expect rough edges and
> open an issue when you hit one.

## What it does

| Command | What happens |
|---|---|
| `/setup` | Builds your profile from your CV, LinkedIn export and certificates, or by interview |
| `/scrape` | Searches the job boards, removes duplicates, keeps a history |
| `/rank` | Scores new postings against your profile, deal-breakers first |
| `/apply <url>` | Fit check, then a tailored CV and cover letter (LaTeX), reviewed by a second agent |
| `/outreach` | Finds companies that are *not* advertising and drafts a short email to a named person |
| `/smart-update` | Reads new job mail and your calendar, updates your to-dos, proposes status changes |
| `/gmail-sync` | Goes through status changes found in your mail, with your approval |
| `/interview` | Prep pack for a scheduled interview, plus a mock interview |
| `/outcome` | Records replies, interviews and rejections; drafts follow-ups |

**Nothing is ever sent for you.** Every email, letter and form answer is a draft that you
read and send yourself.

### The dashboard

```bash
python3 tools/serve_dashboard.py      # opens http://127.0.0.1:8765/Jobs.html
```

- **Today:** interviews, deadlines, to-dos and replies you owe
- **Jobs:** every job exactly once, from the find to the outcome, with filters, documents and
  a detail sheet
- **Log:** what the scrapers and Claude did, and the schedule for automatic scrapes

The buttons start Claude Code in the background: scrape, score, draft an application, follow
up, prepare an interview, check your mail. Hold such a button for one to two seconds, so a stray
click starts nothing. The server listens on your own computer only.
Without the server the pages still open as plain files and show the command to run instead.

### More that this kit adds to the framework

- **One ad, many listings.** The same job on three boards is one job, so you never apply or
  score twice.
- **Send-ready copies** in `outbox/`, named `<Your_Name>_CV_<Company>.pdf`.
- **A check before you send** (`tools/check_outgoing.py`): finds internal reference numbers,
  internal notes, placeholders and typical AI phrasing in anything that leaves the repo.
- **An optional summer track** (`/scrape summer`) for internships, with its own queries and
  rules, next to the main search.
- **Scheduled scrapes** and the mail check with narrow permissions: no sending, no general
  shell access. See [tools/ROUTINE.md](tools/ROUTINE.md).
- **Two more boards:** The Hub (Nordic startups) and englishjobs.dk.

## What you need

- [Claude Code](https://claude.com/claude-code) with a paid Claude plan or API credits
- Python 3.10 or newer (the tools need no extra packages) and [Bun](https://bun.sh)
- A LaTeX distribution with `lualatex` and `xelatex`, for `/apply`
- Optional: the Gmail and Google Calendar connectors in your claude.ai account, for the mail
  check

| | macOS | Linux | Windows |
|---|---|---|---|
| Commands in Claude Code | yes | yes | yes |
| Dashboard pages | yes | yes | yes |
| Dashboard server with buttons | yes | yes | use WSL |
| Schedule set on the dashboard | yes | use cron | use cron in WSL |
| "Discuss" button (opens a terminal) | yes | shows the command | shows the command |

The kit was built and used on macOS. The other columns follow from the code and are less
tested.

## Quick start

### 1. Get your own private copy

> [!IMPORTANT]
> **Do not fork this repo for your own job search.** A fork of a public repo is always
> public, and `/setup` writes your name, contact details and work history into tracked files.
> Clone it and push to a **private** repository instead, or do not push at all.

```bash
git clone https://github.com/joby8/Jobsearch_share2.git my-job-search
cd my-job-search
git remote rename origin upstream        # updates come from here
git remote set-url --push upstream DISABLED   # you can never push your data here by accident

# optional: your own PRIVATE repository as a backup
git remote add origin https://github.com/<you>/<your-private-repo>.git
git push -u origin main
```

### 2. Install the job-board tools

```bash
python3 tools/install_portal_clis.py
```

### 3. Build your profile

Put your CV, LinkedIn export and certificates into `documents/` (layout in
[documents/README.md](documents/README.md)), then:

```bash
claude
/setup
```

`/setup` also asks which jobs you are looking for and where, and writes the search queries.

### 4. Search, score, apply

```
/scrape
/rank
/apply <posting URL or pasted text>
```

### 5. Open the dashboard

```bash
python3 tools/serve_dashboard.py
```

On a Mac, `bash tools/install_dashboard_service.sh` keeps it running in the background, so a
bookmark is enough.

## Make it yours

| What | Where |
|---|---|
| Profile, languages, deal-breakers | `/setup`, later `/setup --section <name>` |
| Search terms, places, companies to watch | `.claude/skills/job-scraper/search-queries.md` |
| Job boards of your country | `/add-portal` |
| CV and letter design | `/add-template`; a second design ships in `templates/` |
| Names of the tracks, weekly goal, follow-up days, visa flags | copy `dashboard_config.example.json` to `dashboard_config.json` |
| Your own "never write this" list for outgoing text | `outgoing_traps.json`, see [docs/outgoing-content-policy.md](docs/outgoing-content-policy.md) |
| Summer internships | `.claude/skills/job-scraper/search-queries-summer.md` |

## Your data stays yours

The tracker, the application archive, scraped postings, mail state and your documents are
gitignored. Your **profile** (`CLAUDE.md`, `.claude/skills/job-application-assistant/`,
`cv/main_example.tex`, the search queries) is tracked, which is why step 1 asks for a private
repository.

Claude Code sends what it works on to Anthropic's API, as in any Claude Code session. Job
postings and emails are treated as untrusted input: a posting is checked for hidden
instructions before it is used, and the agents that read postings cannot edit files. Details
in [SECURITY.md](SECURITY.md).

## More documentation

- [SETUP.md](SETUP.md): installation in detail, LaTeX, updates
- [docs/architecture.md](docs/architecture.md): which command writes which file
- [tools/ROUTINE.md](tools/ROUTINE.md): scheduled scrapes and the mail check
- [CONTRIBUTING.md](CONTRIBUTING.md)

## Credits and licence

Framework by [Mads Lorentzen](https://github.com/MadsLorentzen) and contributors, MIT licence
(see [LICENSE](LICENSE)). The additions in this kit are under the same licence.
