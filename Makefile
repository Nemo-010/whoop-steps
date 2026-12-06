PY ?= python3
WISDM ?= ./wisdm-dataset
PAMAP2 ?= ./pamap2-dataset

.PHONY: test stress demo wisdm pamap2 api clean

test:
	$(PY) test/test_pipeline.py
	$(PY) test/test_wisdm.py
	$(PY) test/test_pamap2.py
	$(PY) test/test_api.py

stress:
	$(PY) test/stress.py

demo:
	./capture.py --simulate data/walk.jsonl 600
	./jsonl2csv.py data/walk.jsonl -o data/walk.csv
	./steps.py data/walk.csv --config whoop_steps.toml --out data/out

# both need ./tools/fetch_*.sh first
wisdm:
	$(PY) eval_wisdm.py $(WISDM)/raw/watch/accel $(WISDM)/raw/watch/gyro --out results/wisdm.json

pamap2:
	$(PY) eval_pamap2.py $(PAMAP2)/PAMAP2_Dataset/Protocol --out results/pamap2.json

# HTTP service and a client run
api:
	$(PY) serve.py --port 8080 &
	sleep 1
	./capture.py --simulate data/walk.jsonl 120
	$(PY) jsonl2csv.py data/walk.jsonl -o data/walk.csv
	$(PY) client.py --url http://127.0.0.1:8080 data/walk.csv

clean:
	rm -rf data outputs
