#!/usr/bin/env bash
# Prints the version of this checkout for the Settings screen, e.g. "1a2b3c4 · 2027-01-31".
dir="$(cd "$(dirname "$0")" && pwd)"
# Only trust git when this folder is really part of the repo, not some repo further up.
git -C "$dir" ls-files --error-unmatch version.sh >/dev/null 2>&1 || { echo unknown; exit 0; }
changed=""
[ -z "$(git -C "$dir" status --porcelain -- .)" ] || changed=" · modified"
echo "$(git -C "$dir" log -1 --format='%h · %cd' --date=short)$changed"
