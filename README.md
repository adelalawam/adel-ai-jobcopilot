# Adel AI JobCopilot

A personal job-search workspace for Adel Alnadi. It discovers vacancies from public job feeds and employer career-board APIs, compares them with an uploaded CV using a transparent heuristic score, drafts cover letters, and tracks applications.

## What works in this release

- Live vacancy retrieval from the public Arbeitnow job-board API (paginated; filtered for Germany and remote roles).
- Optional public Greenhouse and Lever employer vacancy boards configured by board token/site name.
- CV extraction from text-based PDF, DOCX and TXT.
- Candidate-defined target job titles and a default 80% minimum match filter.
- Explainable keyword/skill-overlap matching. The score is a heuristic, not a probability or guarantee of qualification.
- Tailored cover-letter drafts based on the saved CV text and vacancy description.
- SQLite vacancy and application tracking, with one application record per vacancy.
- CSV export of the application tracker.

## Not included / important limitations

- This app does **not** automatically submit applications in this release. It opens the employer's application page and prepares documents for review and submission.
- LinkedIn, Indeed and StepStone do not offer unrestricted public candidate-side APIs for searching every vacancy and submitting applications. Do not scrape behind logins, evade CAPTCHAs, or automate against platform terms. An approved partner agreement or explicitly authorized integration is needed.
- Public Greenhouse/Lever vacancy feeds expose job listings, not blanket permission to submit candidate applications.
- Daily background searches are not run merely because Streamlit is open. For scheduled searches, deploy the app on a persistent host and add an external scheduler/worker with secure access to the profile database and CV. This is intentionally not represented as already implemented.
- The current score is a transparent rules-based indicator. Review each vacancy's mandatory qualifications, language requirements, work authorization, location and salary before applying.

## Run locally (Mac or Windows)

1. Install Python 3.10 or newer.
2. Extract this folder.
3. Run `Start_Mac.command` on macOS (you may need to right-click > Open the first time) or `Start_Windows.bat` on Windows.
4. Open the local Streamlit URL shown in the terminal, usually `http://localhost:8501`.
5. Upload your CV under **My profile & CV** and save your target job titles.
6. Go to **Find jobs** and select how many Arbeitnow pages to retrieve.

Manual alternative:

```bash
python -m venv .venv
# macOS/Linux: source .venv/bin/activate
# Windows: .venv\Scripts\activate
pip install -r requirements.txt
streamlit run app.py
```

## Add employer vacancy feeds

Open **Integrations & settings**. Enter public Greenhouse board tokens or Lever site names, one per line. These are usually the employer's career-board identifiers, not API secrets. Only configure boards you are entitled to access.

## GitHub setup

Create a new **private** repository, for example `adel-ai-jobcopilot`, and upload the contents of this folder. The `.gitignore` excludes `data/`, databases, CV uploads, environment files and secrets. Keep personal CVs and application history out of GitHub.

## Data storage

By default, the SQLite database and uploads are stored in `data/` beside `app.py`. This is suitable for local use. For Streamlit Community Cloud or another ephemeral host, configure persistent storage before relying on saved CVs or application history; local container files may be lost on redeploy/restart.

## Privacy and security

This app processes personal CV data. Use a private repository, a trusted host, persistent storage with restricted access, and backups. Never commit a CV, database, password, cookie, access token or `secrets.toml` file.
