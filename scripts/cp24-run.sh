#!/usr/bin/env bash
set -euo pipefail
state="$GITHUB_WORKSPACE/state"
cd "$GITHUB_WORKSPACE/runtime"
remaining=$(cat "$state/remaining")
# Leave 45 minutes before the runner hard cap for preparation, the current
# position, and artifact publication. At most five slices of a 1440-min budget.
slice=$(( remaining < 315 ? remaining : 315 ))
args=()
module=chesssim.bilateral_cp_global
mode=$(cat "$state/mode")
if [[ "$mode" == preference ]]; then
  module=chesssim.cp_preference_pilot
  args+=(--anchors "$RUNNER_TEMP/cp-preference-anchors")
elif [[ "$mode" == retry ]]; then
  args+=(--retry-report "$state/prior/report.json")
elif [[ -s "$state/prior/selection.json" ]]; then
  args+=(--prior-fit "$state/prior/selection.json")
fi
python -c 'import sys,time,pathlib; time.sleep(int(sys.argv[1])); pathlib.Path(sys.argv[2]).touch()' "$((slice * 60))" "$state/results/STOP" &
timer=$!
trap 'kill "$timer" 2>/dev/null || true; wait "$timer" 2>/dev/null || true' EXIT
set +e
python -m "$module" --player "$PLAYER" --rodent "$RUNNER_TEMP/rodent" --stockfish /usr/games/stockfish --out "$state/results/report.json" --checkpoint-dir "$state/results/checkpoints" --stop-file "$state/results/STOP" "${args[@]}"
rc=$?
set -e
if [[ "$rc" == 0 ]]; then
  test -s "$state/results/report.json"
  echo "more=false" >> "$GITHUB_OUTPUT"
  echo "CP24 $PLAYER completed"
elif [[ "$rc" == 75 ]]; then
  compgen -G "$state/results/checkpoints/*.json" >/dev/null
  remaining=$((remaining-slice))
  printf '%s\n' "$remaining" > "$state/remaining"
  if (( remaining > 0 && SEGMENT < 5 )); then
    echo "more=true" >> "$GITHUB_OUTPUT"
  else
    echo "more=false" >> "$GITHUB_OUTPUT"
    echo "CP24 $PLAYER budget exhausted; not qualified"
  fi
  echo "CP24 $PLAYER paused, $remaining minutes remaining"
else
  echo "CP24 $PLAYER failed with exit $rc; evidence retained" >&2
  exit "$rc"
fi
rm -f "$state/results/STOP" "$state/results/checkpoints/worker.lock"
