# Deploying SkyRec

The deployed app runs in **Replay mode** by default. It needs no secrets and plays back the recorded live run in
`runs/demo/`. Add `GEMINI_API_KEY` as a secret to enable Live mode as well. Live mode builds the synthetic airline DB
on first use, in about 5 s.

What must be in the repo (it is, via `.gitignore` exceptions):

- `runs/demo/`: the Replay snapshot, about 1.4 MB.
- `data/policy_index.npz`: the policy embeddings, about 130 KB.

## Option A: Streamlit Community Cloud (primary)

1. Push the repo to GitHub (public, or private with Cloud access).
2. On https://share.streamlit.io, choose **Create app**, then **Deploy a public app from GitHub**.
   - Repository and branch: yours.
   - Main file path: `app/streamlit_app.py`.
   - **Advanced settings → Python version: 3.12.**
   - Secrets (optional, TOML):
     ```toml
     GEMINI_API_KEY = "..."
     # LANGFUSE_PUBLIC_KEY = "..."  LANGFUSE_SECRET_KEY = "..."  LANGFUSE_HOST = "https://cloud.langfuse.com"
     ```
3. Deploy. Community Cloud installs dependencies from `uv.lock` (its first-priority dependency file). The app adds
   the repo root to `sys.path`, so imports work whether or not the project itself is installed.

Notes:

- Root-level secrets are exposed as environment variables, which is where `core/config.py` reads them.
- The free tier sleeps after inactivity. The first load after a sleep takes about 30 s.
- Leave the secret out for a public demo link, so nobody can spend your Gemini quota.

## Option B: Render (backup, Docker)

1. Render dashboard: **New → Blueprint**, then pick this repo. `render.yaml` defines one Docker web service with a
   health check.
2. Optionally set `GEMINI_API_KEY` in the service's environment.
3. The Dockerfile installs from `uv.lock` (frozen), seeds the DB at build time and serves on `$PORT`.

## Local Docker

```bash
docker build -t skyrec .
docker run -p 8501:8501 skyrec                                   # Replay only
docker run -p 8501:8501 -e GEMINI_API_KEY=... skyrec             # Replay + Live
```

## Before a demo

- Run `make record-demo` to re-record the Replay snapshot from a fresh live run, then commit `runs/demo/`.
- Run `make eval` and `make test`.
- Check the Value tab: the baseline comes from the latest `make baseline` run and is labelled as a simulation.
