#!/bin/sh
# Fetch WISDM 2.0 (UCI 507) and extract the watch sensor files.
#
# The server sends the zip chunked and ignores Range requests, so a plain
# download is the only option; it also refuses nothing, so resume does not work.
# Total is ~310 MB, of which the watch accel + gyro files are ~330 MB extracted.
#
#     ./tools/fetch_wisdm.sh [dest]      # default ./wisdm-dataset
set -eu

DEST=${1:-./wisdm-dataset}
URL='https://archive.ics.uci.edu/static/public/507/wisdm+smartphone+and+smartwatch+activity+and+biometrics+dataset.zip'

mkdir -p "$DEST"
cd "$DEST"

if [ ! -f outer.zip ]; then
    echo ">> downloading 310 MB"
    curl -L --fail -o outer.zip "$URL"
fi

if [ ! -f wisdm-dataset.zip ]; then
    echo ">> unwrapping nested archive"
    unzip -o -q outer.zip wisdm-dataset.zip
fi

if [ ! -d raw/watch/accel ]; then
    echo ">> extracting raw/watch"
    unzip -o -j -q wisdm-dataset.zip 'wisdm-dataset/raw/watch/accel/*' -d raw/watch/accel
    unzip -o -j -q wisdm-dataset.zip 'wisdm-dataset/raw/watch/gyro/*' -d raw/watch/gyro
fi

echo ">> ready: $(ls raw/watch/accel/*.txt | wc -l) accel files, $(ls raw/watch/gyro/*.txt | wc -l) gyro files"
echo ">> now: python3 eval_wisdm.py $DEST/raw/watch/accel $DEST/raw/watch/gyro --out results/wisdm.json"
