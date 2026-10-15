# SkyRec — common tasks. Requires uv (https://docs.astral.sh/uv/).
UV ?= uv
RUN = $(UV) run

.PHONY: install seed app run-cli baseline record-demo test eval lint

install:            ## Create .venv with Python 3.12 and install deps
	$(UV) sync --all-extras

seed: install       ## Build the SQLite DB and the policy embedding index
	$(RUN) python -m scripts.seed
	$(RUN) python -c "from core.rag import build_index; print(build_index())"

app:                ## Launch the Streamlit ops UI                     (Phase 5)
	$(RUN) streamlit run app/streamlit_app.py

run-cli:            ## Closure scenario in the terminal. ARGS="--offline --auto-approve --extend"
	$(RUN) python -m agents.cli $(ARGS)

baseline:           ## Baseline simulation (sequential, LLM per booking) vs latest SkyRec run. ARGS="--sample 30"
	$(RUN) python -m agents.baseline $(ARGS)

record-demo:        ## Produce runs/demo/ from a live run for Replay mode (Phase 6)
	$(RUN) python -m scripts.record_demo

test:               ## Run pytest
	$(RUN) pytest -q

eval:               ## Score policy compliance on the golden set      (Phase 6)
	$(RUN) python -m evals.run_evals

lint:
	$(RUN) ruff check .
