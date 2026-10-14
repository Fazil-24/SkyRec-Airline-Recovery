# SkyRec — common tasks. Requires uv (https://docs.astral.sh/uv/).
UV ?= uv
RUN = $(UV) run

.PHONY: install seed app run-cli record-demo test eval lint

install:            ## Create .venv with Python 3.12 and install deps
	$(UV) sync

seed: install       ## Build SQLite DB and policy embedding index   (Phase 2 / 4)
	$(RUN) python -m scripts.seed

app:                ## Launch the Streamlit ops UI                     (Phase 5)
	$(RUN) streamlit run app/streamlit_app.py

run-cli:            ## Closure scenario in the terminal. ARGS="--offline --auto-approve --extend"
	$(RUN) python -m agents.cli $(ARGS)

record-demo:        ## Produce runs/demo/ from a live run for Replay mode (Phase 6)
	$(RUN) python -m scripts.record_demo

test:               ## Run pytest
	$(RUN) pytest -q

eval:               ## Score policy compliance on the golden set      (Phase 6)
	$(RUN) python -m evals.run_evals

lint:
	$(RUN) ruff check .
