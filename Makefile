.PHONY: install data test eval demo serve clean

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

serve:           ## API + review workbench at http://127.0.0.1:5000
	$(PY) -m roundhouse serve

clean:
	rm -rf var data/synthetic .pytest_cache
