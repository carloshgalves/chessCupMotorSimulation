"""Run the authorized cohort with four workers and resumable position journals."""
import argparse
from concurrent.futures import ThreadPoolExecutor, as_completed
import json
import os
from pathlib import Path
import subprocess
import sys
import threading
import time

from chesssim.measured_calibration import checked_report, exclusive, experiment_identity


def progress(directory):
    return sum(p.stat().st_size for p in directory.glob("*.json*"))


def allowance(previous, segment_minutes, budget=86400):
    spent = previous.get("elapsed_seconds", 0)
    return spent, min(segment_minutes * 60, max(0, budget - spent))


def atomic(path, value):
    temporary = path.with_suffix(".tmp")
    with temporary.open("w") as stream:
        json.dump(value, stream, sort_keys=True, indent=2, allow_nan=False)
        stream.flush()
        os.fsync(stream.fileno())
    temporary.replace(path)


def run_queue(args):
    plan = json.loads(args.plan.read_text())
    args.state.mkdir(parents=True, exist_ok=True)
    lock = threading.Lock()
    statuses = {}
    summary_path = args.state / (args.action + "-status.json")
    if summary_path.exists():
        statuses.update(json.loads(summary_path.read_text())["players"])

    def update(slug, **values):
        with lock:
            statuses[slug] = {**statuses.get(slug, {}), **values, "updated_unix": time.time()}
            atomic(summary_path, {"schema": "response-cohort-progress-v1", "action": args.action,
                                  "players": statuses, "read_only_frozen": plan["read_only_frozen"],
                                  "workers": args.workers, "automatic_activation": False})
        print("RESPONSE_QUEUE", args.action, slug, values.get("status"), flush=True)

    def player(slug):
        identity = experiment_identity(args, slug)
        directory = args.state / args.action / slug
        directory.mkdir(parents=True, exist_ok=True)
        if args.action == "run":
            preflight = args.state / "preflight" / slug
            proof = preflight / "preflight.json"
            blocked = preflight / "report.json"
            if blocked.exists():
                doc = checked_report(blocked, identity)
                if doc.get("status") == "INSUFFICIENT_FIT_CORPUS":
                    update(slug, status=doc["status"], report=str(blocked))
                    return
            if not proof.exists() or checked_report(proof, identity).get("status") != "PREFLIGHT_PASSED":
                update(slug, status="PREFLIGHT_NOT_PASSED")
                return
        report = directory / ("preflight.json" if args.action == "preflight" else "report.json")
        if (directory / "report.json").exists():
            report = directory / "report.json"
        if report.exists():
            update(slug, status=checked_report(report, identity)["status"], report=str(report))
            return
        prior = statuses.get(slug, {})
        segment, failures = prior.get("segments", 0), 0
        stalls = prior.get("stalls", 0)
        while not report.exists():
            spent, seconds = allowance(statuses.get(slug, {}), args.segment_minutes)
            if seconds < 1 or stalls >= 2:
                update(slug, status="BUDGET_EXHAUSTED" if seconds < 1 else "NO_PROGRESS")
                return
            before = progress(directory)
            segment += 1
            command = [sys.executable, "-u", "-m", "chesssim.measured_calibration", "run",
                       "--player", slug, "--plan", str(args.plan), "--inventory", str(args.inventory),
                       "--state", str(directory), "--rodent", str(args.rodent),
                       "--stockfish", str(args.stockfish), "--segment-minutes", str(seconds / 60)]
            if args.action == "preflight":
                command.append("--preflight")
            # Reserve the slice first. A crash cannot reset the budget.
            update(slug, status="RUNNING", segments=segment, elapsed_seconds=spent + seconds)
            start = time.monotonic()
            with (directory / f"segment-{segment}-{time.time_ns()}.log").open("w") as stream:
                with subprocess.Popen(command, stdout=stream, stderr=subprocess.STDOUT,
                                      start_new_session=True) as result:
                    try:
                        result.wait(timeout=seconds + 120)
                    except subprocess.TimeoutExpired:
                        os.killpg(result.pid, 9)
                        result.wait()
            stalls = 0 if progress(directory) > before else stalls + 1
            update(slug, status="CHECKPOINT", elapsed_seconds=spent + time.monotonic() - start,
                   stalls=stalls)
            if result.returncode:
                failures += 1
                update(slug, status="WORKER_FAILED", returncode=result.returncode, segments=segment)
                if failures >= 3:
                    return
            else:
                failures = 0
            # A corpus deficit completes the data assessment during preflight.
            if args.action == "preflight" and (directory / "report.json").exists():
                report = directory / "report.json"
        update(slug, status=checked_report(report, identity)["status"], report=str(report), segments=segment)

    with ThreadPoolExecutor(max_workers=args.workers) as pool:
        tasks = {pool.submit(player, slug): slug for slug in sorted(plan["players"])}
        for task in as_completed(tasks):
            try:
                task.result()
            except Exception as exc:
                update(tasks[task], status="COORDINATOR_ERROR", error=str(exc))
    return statuses


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("preflight", "run", "all"))
    parser.add_argument("--plan", type=Path, required=True)
    parser.add_argument("--inventory", type=Path, required=True)
    parser.add_argument("--state", type=Path, required=True)
    parser.add_argument("--rodent", type=Path, default=Path("/opt/rodent"))
    parser.add_argument("--stockfish", type=Path, default=Path("/usr/games/stockfish"))
    parser.add_argument("--workers", type=int, default=4)
    parser.add_argument("--segment-minutes", type=float, default=315)
    parser.add_argument("--stay-alive", action="store_true")
    args = parser.parse_args()
    if not 1 <= args.workers <= 4 or not 0 < args.segment_minutes <= 315:
        parser.error("Use one to four workers and segments up to 315 minutes")
    with exclusive(args.state):
        if args.action == "all":
            args.action = "preflight"
            run_queue(args)
            args.action = "run"
        run_queue(args)
    print("RESPONSE_COHORT_FINISHED", flush=True)
    while args.stay_alive:
        time.sleep(60)


if __name__ == "__main__":
    main()
