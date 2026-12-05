PY ?= python3

.PHONY: test stress demo clean

test:
	$(PY) test/test_pipeline.py

stress:
	$(PY) test/stress.py

demo:
	./capture.py --simulate data/walk.jsonl 600
	./jsonl2csv.py data/walk.jsonl -o data/walk.csv
	./steps.py data/walk.csv --config whoop_steps.toml --out data/out

clean:
	rm -rf data outputs
