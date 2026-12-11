#!/usr/bin/env bash
set -euo pipefail
destination="${1:?Usage: cp-preference-anchors.sh destination}"
tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT
fetch_anchor() {
  local slug="$1" artifact="$2" sha="$3"
  gh api "repos/$GITHUB_REPOSITORY/actions/artifacts/$artifact/zip" > "$tmp/anchor.zip"
  printf '%s  %s\n' "$sha" "$tmp/anchor.zip" | sha256sum -c -
  mkdir -p "$destination/$slug/results"
  unzip -p "$tmp/anchor.zip" results/report.json > "$destination/$slug/results/report.json"
  test -s "$destination/$slug/results/report.json"
}
# Immutable V5 final artifacts from run 48779001522.
fetch_anchor mequinho 16552806949 b6e5ae98c325fecfa05bfa13daf55a08f12c2d1c9b1d4b5e7e570700f8534e25
fetch_anchor leko 16569125143 9c5eda256131cbc1a971ef8104cabcfd32e70a8c7c3e9dd5c145fcd3e5a725d6
