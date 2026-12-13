#!/usr/bin/env bash
set -euo pipefail
read -r -a players <<< "$PAIR"
[[ ${#players[@]} -ge 1 && ${#players[@]} -le 2 && "$SEGMENT" =~ ^[1-5]$ ]]
work="$RUNNER_TEMP/roster32"
mkdir -p "$work" state
if [[ "$1" == start ]]; then
  for player in "${players[@]}"; do
    [[ "$player" =~ ^[a-z-]+$ ]]
    if (( SEGMENT > 1 )); then
      test -d "state/$player"
      if [[ -s "state/$player/report.json" ]]; then continue; fi
    fi
    mkdir -p "state/$player"
    nohup bash "$0" worker "$player" >"state/$player/s$SEGMENT.log" 2>&1 </dev/null &
    echo "$!" > "$work/$player.pid"
  done
  for player in "${players[@]}"; do
    [[ -s "$work/$player.pid" ]] || continue
    log="state/$player/s$SEGMENT.log"
    until grep -qE '^(MEASURE|PREFLIGHT_OK) ' "$log"; do
      if [[ -f "$work/$player.done" ]] || ! kill -0 "$(cat "$work/$player.pid")" 2>/dev/null; then
        tail -40 "$log"
        echo "::error::Failed to start $player"
        exit 1
      fi
      sleep 2
    done
    tail -4 "$log"
  done
elif [[ "$1" == worker ]]; then
  player=$2
  args=()
  if [[ "$SMOKE" == true ]]; then args+=(--smoke); fi
  minutes=315
  if (( SEGMENT == 5 )); then minutes=180; fi
  # Timer stays in the worker shell and is removed on a normal exit.
  python -c 'import sys,time,pathlib; time.sleep(int(sys.argv[1])*60); pathlib.Path(sys.argv[2]).touch()' \
    "$minutes" "$work/$player.stop" &
  timer=$!
  rc=0
  python -u -m chesssim.roster_calibration --player "$player" --state "state/$player" \
    --rodent "$RUNNER_TEMP/rodent" --anchors "$work" --stop-file "$work/$player.stop" "${args[@]}" || rc=$?
  kill "$timer" 2>/dev/null || true
  echo "$rc" > "$work/$player.tmp"
  mv "$work/$player.tmp" "$work/$player.done"
elif [[ "$1" == collect ]]; then
  more=false
  rc=0
  for player in "${players[@]}"; do
    [[ -s "$work/$player.pid" ]] || continue
    while [[ ! -e "$work/$player.done" ]] && kill -0 "$(cat "$work/$player.pid")" 2>/dev/null; do
      sleep 5
    done
    tail -30 "state/$player/s$SEGMENT.log"
    if [[ ! -s "$work/$player.done" || "$(cat "$work/$player.done")" != 0 ]]; then
      rc=1
    elif [[ "$SMOKE" == true ]]; then
      test -s "state/$player/smoke.json" || rc=1
    elif [[ ! -s "state/$player/report.json" ]]; then
      if [[ -f "$work/$player.stop" && "$SEGMENT" -lt 5 ]]; then
        more=true
      else
        echo "::error::No completed report for $player within budget"
        rc=1
      fi
    fi
  done
  echo "more=$more" >> "$GITHUB_OUTPUT"
  exit "$rc"
else
  exit 2
fi
