# TEAM.md: who does what, and how to work without stepping on each other

Read `CLAUDE.md` §10 for lanes and `ARCHITECTURE.md` §10 for the 60-second explanation everyone must be able to give.

## Lanes
| Lane | Who | Owns (only you edit these) | First job |
|---|---|---|---|
| 1 Core + integration | Madhav (his PC, Claude Code) | `src/logpulse/**`, `config/`, `scripts/`, `tests/`, `.github/`, `CLAUDE.md`, `ARCHITECTURE.md`, `requirements*` | parser, detectors, all agents; merges every PR into `main` |
| 2 Dashboard + Docker | Kiyo (own laptop, Claude Code) | `app/`, `Dockerfile`, `docker-compose.yml`, `.dockerignore` | dashboard pages 1–3 |
| 3 Data + robustness | teammate 3 | `docs/data-notes.md`, `docs/robustness.md`, `data/labels/`, `notebooks/` | data notes for the Day 1 checkpoint |
| 4 Product + pitch | teammate 4 | `README.md`, `JUDGING.md`, `docs/pitch/`, `docs/demo-script.md` | mentor answers + README test |

Need a change in someone else's files? Open an issue and tag them. `schema.py`, `store.py`, `requirements.txt` and `config/` change only on Madhav's PC.

## Setup (everyone, ~15 minutes)
1. Accept the GitHub invite to `Parit-gupta/Bosch_Hackathon`.
2. Install Python 3.11: Windows `winget install -e --id Python.Python.3.11` (or python.org); macOS `brew install python@3.11`.
3. Clone and install:
   ```powershell
   git clone https://github.com/Parit-gupta/Bosch_Hackathon.git
   cd Bosch_Hackathon
   py -3.11 -m venv .venv
   .\.venv\Scripts\python.exe -m pip install -r requirements.txt
   .\.venv\Scripts\python.exe -m pip install -e .
   .\.venv\Scripts\python.exe -m logpulse run data/sample/OpenStack_2k.log
   .\.venv\Scripts\python.exe -m streamlit run app/dashboard.py
   ```
   macOS/Linux: `python3.11 -m venv .venv && source .venv/bin/activate`, then the same `pip` and `python -m` commands.
4. If anything fails, open an issue with the exact command and the full error text. Lane 4: that is your "can someone else run it?" test.

## Git rules
- `main` always runs. **Only Madhav's session merges into `main`.** Never push to `main` directly.
- One branch per task, named `<lane>/<topic>`, e.g. `dashboard/overview-page`, `data/openstack-notes`, `pitch/judging`.
  ```powershell
  git checkout main
  git pull --rebase
  git checkout -b dashboard/overview-page
  # ...work, then:
  git add app/
  git commit -m "dashboard: overview page shows profile and service tiles"
  git pull --rebase origin main
  git push -u origin dashboard/overview-page
  ```
  Then open a pull request on GitHub. CI must pass; Madhav's PC runs the demo and merges.
- Commit messages: `<area>: <what works now>`. No `Co-Authored-By` lines.
- Never commit `.env`, `data/raw/`, `*.duckdb` or `artifacts/`.
- Pull `main` often (`git pull --rebase origin main`): Madhav pushes new core features through the day.

## First 30 minutes
- **Kiyo:** setup, run the sample, open the stub dashboard, then start page 1 (Overview). Paste the kickoff prompt below into Claude Code.
- **Teammate 3:** setup, then open `data/sample/OpenStack_2k.log` and fill `docs/data-notes.md` (services, time range, levels, frequent messages, anything that looks like trouble). Run `python scripts/get_data.py --full` for the full OpenStack data (5.4 MB) and note where the failures are.
- **Teammate 4:** ask the mentors the questions in `CLAUDE.md` §15 and write the answers in the pinned "Mentor answers" issue. Then follow `README.md` on your own laptop from scratch and open an issue for every snag. Then start `JUDGING.md`.

## Frontend and Docker
Whoever builds the dashboard and Docker: start with [`docs/FRONTEND_HANDOVER.md`](FRONTEND_HANDOVER.md) (data that exists now, code snippets, the API plan if you build a separate web app, a Dockerfile starting point).

## Kickoff prompt for Kiyo's Claude Code
```text
Read CLAUDE.md and ARCHITECTURE.md fully. I am lane 2 (dashboard + Docker). I own ONLY app/, Dockerfile,
docker-compose.yml and .dockerignore; never edit other files (open an issue instead).
Read data only through logpulse.store.try_read_df / read_df (short-lived read-only connections, never hold the
DuckDB file open) and the tables and JSON columns defined in src/logpulse/schema.py (CLAUDE.md §5).
Build the Streamlit pages in CLAUDE.md §7 order, starting with 1 Overview, 2 Trends, 3 Anomalies. Every page must
handle empty tables gracefully (the core fills windows/anomalies during Day 1; incidents/predictions on Day 2).
The Ask page calls logpulse.agents.advisor_agent.answer(question). The Agents page reads
logpulse.trace.read_trace(). Use plotly for charts. Pin nothing new: if you need a package, ask Madhav.
Work on a branch dashboard/<topic>, one PR per page, commit message "dashboard: <what works now>",
no Co-Authored-By lines. Before each PR: python -m logpulse run data/sample/OpenStack_2k.log, then
streamlit run app/dashboard.py and click through every page.
```

## Filing an issue
Title: what broke. Body: the exact command, what you expected, what happened, and the full output. Label it with your lane (`lane:core`, `lane:dashboard`, `lane:data`, `lane:pitch`).
