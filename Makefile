.PHONY: install data test eval eval-ask demo demo-keep ask serve clean

PY ?= python3

install:
	$(PY) -m pip install -r requirements-dev.txt

data:            ## generate the synthetic collection (78 sheets + answer key)
	$(PY) scripts/make_synthetic_data.py data/synthetic

test:
	$(PY) -m pytest

eval: data       ## measure the pipeline against the synthetic answer key
	$(PY) scripts/evaluate_gold.py data/synthetic --out docs/results

demo: data       ## scripted end-to-end walk-through, normal and exception paths
	$(PY) scripts/demo.py data/synthetic

eval-ask:        ## 70 predefined questions against the Ask agent; writes docs/results/ask_*
	$(PY) scripts/evaluate_ask.py --out docs/results
	$(PY) scripts/render_traces.py

demo-keep: data  ## demo, and keep the catalogue in var/demo for `make ask` and `make serve`
	rm -rf var/demo
	$(PY) scripts/demo.py data/synthetic var/demo > /dev/null
	@echo "kept var/demo; try: make ask Q='Which boiler drawings do we hold for class N4?'"

ask:             ## make ask Q="your question" (uses var/demo)
	ROUNDHOUSE_DATA=var/demo $(PY) -m roundhouse ask "$(Q)"

serve:           ## API + review workbench at http://127.0.0.1:5000
	ROUNDHOUSE_DATA=$${ROUNDHOUSE_DATA:-var} $(PY) -m roundhouse serve

clean:
	rm -rf var data/synthetic .pytest_cache
