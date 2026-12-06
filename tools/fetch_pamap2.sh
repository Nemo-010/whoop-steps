#!/bin/sh
# Fetch PAMAP2 (UCI 231) and extract the protocol recordings.
#
# The server sends the archive chunked and ignores Range, so this is one
# sequential pass and cannot be resumed. Inner archive is stored, not deflated,
# so it can be unwrapped cheaply.
#
#     ./tools/fetch_pamap2.sh [dest]      # default ./pamap2-dataset
set -eu

DEST=${1:-./pamap2-dataset}
URL='https://archive.ics.uci.edu/static/public/231/pamap2+physical+activity+monitoring.zip'

mkdir -p "$DEST"
cd "$DEST"

if [ ! -f outer.zip ]; then
    echo ">> downloading 656 MB"
    curl -L --fail -o outer.zip "$URL"
fi

if [ ! -f PAMAP2_Dataset.zip ]; then
    echo ">> unwrapping nested archive"
    unzip -o -q outer.zip PAMAP2_Dataset.zip
fi

if [ ! -d PAMAP2_Dataset/Protocol ]; then
    echo ">> extracting protocol recordings (1.3 GB)"
    unzip -o -q PAMAP2_Dataset.zip 'PAMAP2_Dataset/Protocol/*'
fi

echo ">> ready: $(ls PAMAP2_Dataset/Protocol/*.dat | wc -l) subjects"
echo ">> now: python3 eval_pamap2.py $DEST/PAMAP2_Dataset/Protocol --out results/pamap2.json"
