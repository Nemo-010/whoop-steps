PY ?= python3
WISDM ?= $(if $(WISDM_DIR),$(WISDM_DIR)/raw/watch,)

.PHONY: test stress demo wisdm sweep clean

test:
	$(PY) test/test_pipeline.py
	$(PY) test/test_wisdm.py

stress:
	$(PY) test/stress.py

demo:
	./capture.py --simulate data/walk.jsonl 600
	./jsonl2csv.py data/walk.jsonl -o data/walk.csv
	./steps.py data/walk.csv --config whoop_steps.toml --out data/out

# needs an extract of WISDM 2.0 (UCI 507); see WISDM.md
wisdm:
	$(PY) eval_wisdm.py $(WISDM)/accel $(WISDM)/gyro --out results/wisdm.json

sweep:
	$(PY) sweep.py $(WISDM)/accel $(WISDM)/gyro --subjects 10

clean:
	rm -rf data outputs
