#!/usr/bin/env bash
set -euo pipefail
state="$GITHUB_WORKSPACE/state"
mkdir -p "$state/results/checkpoints" "$state/prior"
fetch() { gh run download "$1" --repo "$GITHUB_REPOSITORY" --name "$2" --dir "$3"; }
fit() {
  for run in 45918461269 45913126242 45888949887; do
    if fetch "$run" "cp-fit-$PLAYER" "$state/prior"; then
      test -s "$state/prior/selection.json"
      break
    fi
  done
}
if [[ "$SEGMENT" == 1 ]]; then
  ref="$GITHUB_SHA"
  mode=fit
  remaining=1440
  if [[ "${PREFERENCE:-false}" == true ]]; then
    test "${DIRECTIONAL:-false}" == false
    case "$PLAYER" in mequinho|leko) ;; *) exit 2 ;; esac
    mode=preference
  elif [[ "${DIRECTIONAL:-false}" == true ]]; then
    read -r run segment expected < <(python - "$GITHUB_WORKSPACE/control/docs/evidence/cp-directional-recovery.json" "$PLAYER" <<'PY'
import json, sys
m = json.load(open(sys.argv[1], encoding="utf-8"))
a = m["players"][sys.argv[2]]
print(a.get("run_id", m.get("run_id")), a["segment"], a["report_sha256"])
PY
)
    fetch "$run" "cp24-$PLAYER-s$segment" "$state/recovery-evidence"
    printf '%s  %s\n' "$expected" "$state/recovery-evidence/results/report.json" | sha256sum -c -
    PYTHONPATH="$GITHUB_WORKSPACE/control/src${PYTHONPATH:+:$PYTHONPATH}" python "$GITHUB_WORKSPACE/control/scripts/prepare_cp_v5_anchor.py" "$state/recovery-evidence" "$state/prior" "$GITHUB_WORKSPACE/control/docs/evidence/cp-directional-recovery.json" "$PLAYER"
    rm -rf "$state/recovery-evidence"
    mode=retry
  else
  case "$PLAYER" in
    carlsen|leko|svidler|kamsky)
      ref=ba37648468789a6d93c1e7061e50d024c1c91f3d
      mode=retry
      remaining=1080
      fetch 47018924725 "cp-followup-recovery-$PLAYER" "$state/results"
      fetch 46726425752 "cp-global-$PLAYER" "$state/prior"
      ;;
    nepomniachtchi)
      ref=7a11179cac57e8b34d5323a4b92900c90a3baf28
      mode=retry
      remaining=1080
      fetch 46548497340 "cp-global-targeted-$PLAYER" "$state/results"
      fetch 46486829601 "cp-global-$PLAYER" "$state/prior"
      ;;
    gaprindashvili|judit-polgar)
      ref=7a11179cac57e8b34d5323a4b92900c90a3baf28
      remaining=1080
      fetch 46548503640 "cp-global-$PLAYER" "$state/results"
      fit
      ;;
    aronian|gelfand|grischuk|ding-liren|bronstein|gligoric|mamedyarov|mequinho)
      # The previous workflow is serialized by the same concurrency group.
      # Inspect its final artifact before allocating more calibration CPU.
      ref=ba37648468789a6d93c1e7061e50d024c1c91f3d
      fetch 47018924725 "cp-followup-wave3-$PLAYER" "$state/results"
      if [[ ! -s "$state/results/report.json" ]]; then
        remaining=1080
        fit
      fi
      ;;
    hou-yifan)
      mode=retry
      fetch 46548503640 "cp-global-$PLAYER" "$state/prior"
      ;;
    kosteniuk)
      mode=retry
      fetch 46548497340 "cp-global-targeted-$PLAYER" "$state/prior"
      ;;
    caruana|karjakin|wesley-so)
      mode=retry
      fetch 46726425752 "cp-global-$PLAYER" "$state/prior"
      ;;
    *) fit ;;
  esac
  fi
  if [[ "$mode" == retry ]]; then test -s "$state/prior/report.json"; fi
  if [[ "$remaining" == 1080 && ! -s "$state/results/report.json" ]]; then
    # Refuse to silently discard a published partial trajectory.
    compgen -G "$state/results/checkpoints/*.json" >/dev/null
  fi
  printf '%s\n' "$ref" > "$state/ref"
  printf '%s\n' "$mode" > "$state/mode"
  printf '%s\n' "$remaining" > "$state/remaining"
  printf '%s\n' "$PLAYER" > "$state/player"
else
  test "$(cat "$state/player")" = "$PLAYER"
fi
rm -f "$state/results/STOP" "$state/results/checkpoints/worker.lock"
if [[ -s "$state/results/report.json" ]]; then
  echo "CP24 $PLAYER existing final report preserved"
  echo "more=false" >> "$GITHUB_OUTPUT"
elif (( $(cat "$state/remaining") <= 0 )); then
  echo "CP24 $PLAYER budget exhausted; checkpoints preserved"
  echo "more=false" >> "$GITHUB_OUTPUT"
else
  echo "more=true" >> "$GITHUB_OUTPUT"
  echo "ref=$(cat "$state/ref")" >> "$GITHUB_OUTPUT"
fi
