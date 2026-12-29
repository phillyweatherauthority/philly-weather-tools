#!/usr/bin/env python3
"""Reliable scheduler for this repo's workflows.

GitHub drops many scheduled (cron) runs when it is busy - some of ours fired only twice a day.
This script runs inside one long Actions job: every minute it reads the cron lines already written
in each workflow file and starts any workflow that is due with a workflow_dispatch, which GitHub
always honors. Before the 6-hour job limit it starts the next scheduler run and exits.

The workflows keep their own cron lines as a backup; duplicate starts are harmless because each
workflow skips work that is already published and shares a concurrency group.
"""
import os
import re
import subprocess
import time
from datetime import datetime, timezone
from pathlib import Path

REPO = os.environ["GITHUB_REPOSITORY"]
WF = Path(".github/workflows")
SELF = "scheduler.yml"
RUN_FOR = 5 * 3600 + 40 * 60       # leave room under the 6-hour limit


def log(*a):
    print(datetime.now(timezone.utc).strftime("%H:%M:%S"), *a, flush=True)


def field_match(spec, value, lo):
    for part in spec.split(","):
        step = 1
        if "/" in part:
            part, step = part.split("/")
            step = int(step)
        if part == "*":
            a, b = lo, 10 ** 6
        elif "-" in part:
            a, b = map(int, part.split("-"))
        else:
            a = b = int(part)
            if step > 1:
                b = 10 ** 6
        if a <= value <= b and (value - a) % step == 0:
            return True
    return False


def due(cron, t):
    m, h, dom, mon, dow = cron.split()
    return (field_match(m, t.minute, 0) and field_match(h, t.hour, 0) and field_match(dom, t.day, 1)
            and field_match(mon, t.month, 1) and field_match(dow, (t.weekday() + 1) % 7, 0))


def load():
    """[(workflow file, cron, inputs)] from every workflow that can be dispatched."""
    jobs = []
    for f in sorted(WF.glob("*.yml")):
        if f.name == SELF:
            continue
        text = f.read_text()
        if "workflow_dispatch" not in text:
            continue
        has_model = re.search(r"^\s+model:\s*$", text.split("\njobs:")[0], re.M) is not None   # an input, not a job called model
        for mt in re.finditer(r"""-\s*cron:\s*["']([^"']+)["'][ \t]*(?:#[ \t]*(\S+))?""", text):
            cron, note = mt.group(1).strip(), mt.group(2)
            inputs = {"model": note} if has_model and note else {}
            jobs.append((f.name, cron, inputs))
    return jobs


def dispatch(name, inputs):
    cmd = ["gh", "api", "-X", "POST", f"repos/{REPO}/actions/workflows/{name}/dispatches", "-f", "ref=main"]
    for k, v in inputs.items():
        cmd += ["-f", f"inputs[{k}]={v}"]
    r = subprocess.run(cmd, capture_output=True, text=True)
    log("start", name, inputs or "", "ok" if r.returncode == 0 else f"FAILED {r.stderr.strip()[:120]}")


def main():
    jobs = load()
    log(f"{len(jobs)} schedules from {len({j[0] for j in jobs})} workflows")
    for j in jobs:
        log("  ", *j)
    start = time.time()
    last = None
    while time.time() - start < RUN_FOR:
        t = datetime.now(timezone.utc).replace(second=0, microsecond=0)
        if t != last:
            last = t
            for name, cron, inputs in jobs:
                if due(cron, t):
                    dispatch(name, inputs)
        time.sleep(20)
    dispatch(SELF, {})
    log("handed off to the next scheduler run")


if __name__ == "__main__":
    main()
