#!/bin/sh
# Builds dist/mc-helper.zip (the whole helper) and dist/mc-helper-extension.zip (for signing).
set -e
cd "$(dirname "$0")"
rm -rf dist && mkdir -p dist/mc-helper
cp -r start.bat README.txt app extension python dist/mc-helper/
find dist/mc-helper -name __pycache__ -type d -prune -exec rm -rf {} +
(cd dist && zip -qr mc-helper.zip mc-helper)
(cd extension && zip -q ../dist/mc-helper-extension.zip manifest.json background.js)
rm -rf dist/mc-helper
ls -l dist
