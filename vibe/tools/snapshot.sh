#!/bin/sh
# usage: vibe/tools/snapshot.sh NN-name file [file...]
# Copies the files exactly as generated into vibe/generated/NN-name/ so the
# Vibe coding page can show them next to their final versions.
set -e
dest="vibe/generated/$1"; shift
for f in "$@"; do mkdir -p "$dest/$(dirname "$f")"; cp "$f" "$dest/$f"; done
