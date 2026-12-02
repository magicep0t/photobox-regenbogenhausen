#!/bin/bash
# Download the body model for the photo filters (19 MB, not in git) and check it.
# deploy.sh runs this on the laptop; see backend/photobox/filters/models/README.md.
set -euo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")/../backend/photobox/filters/models"

FILE=movenet_multipose_lightning.onnx
URL=https://huggingface.co/Xenova/movenet-multipose-lightning/resolve/main/onnx/model.onnx
SHA256=60f724a56f0119d22d2afcf530019db307c77d4ea598eb5bd53bb65afe93930d

check() { echo "$SHA256  $1" | sha256sum --check --status 2>/dev/null; }

if check "$FILE"; then exit 0; fi
echo "Downloading $FILE …"
curl -fL --progress-bar -o "$FILE.part" "$URL"
check "$FILE.part" || { echo "$FILE: wrong checksum, not used" >&2; exit 1; }
mv "$FILE.part" "$FILE"
