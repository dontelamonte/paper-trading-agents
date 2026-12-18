"""Records the last run of each agent so the dashboard can show health."""
import json
import os
from datetime import datetime, timezone


def record_run(data_dir, command, ok, message=""):
    path = os.path.join(data_dir, "runs.json")
    runs = {}
    if os.path.exists(path):
        try:
            with open(path) as fh:
                runs = json.load(fh)
        except ValueError:
            runs = {}
    runs[command] = {"time": datetime.now(timezone.utc).isoformat(timespec="seconds"), "ok": ok,
                     "message": message[:300]}
    os.makedirs(data_dir, exist_ok=True)
    with open(path, "w") as fh:
        json.dump(runs, fh, indent=2)


def load_runs(data_dir):
    path = os.path.join(data_dir, "runs.json")
    if not os.path.exists(path):
        return {}
    with open(path) as fh:
        return json.load(fh)
