"""Upload the dashboard to Vercel as a static site (production, public link).

Needs a Vercel token in config.json under "vercel" (or the VERCEL_TOKEN environment
variable). config.json is git-ignored, so the token never reaches GitHub.
"""
import base64
import os

import requests

from .core.http import DataError

API = "https://api.vercel.com/v13/deployments"


def publish(html_path, config):
    vc = config.get("vercel", {})
    token = os.environ.get("VERCEL_TOKEN") or vc.get("token")
    if not token:
        raise DataError("no Vercel token: add \"vercel\": {\"token\": \"...\"} to config.json")
    project = vc.get("project", "paper-trading-dashboard")
    with open(html_path, "rb") as fh:
        data = base64.b64encode(fh.read()).decode()
    params = {"teamId": vc["team_id"]} if vc.get("team_id") else {}
    body = {
        "name": project, "project": project, "target": "production",
        "files": [{"file": "index.html", "data": data, "encoding": "base64"}],
        "projectSettings": {"framework": None, "buildCommand": None, "outputDirectory": None},
    }
    try:
        resp = requests.post(API, params=params, json=body, timeout=60,
                             headers={"Authorization": f"Bearer {token}"})
    except requests.RequestException as exc:
        raise DataError(f"Vercel upload failed: {exc}")
    if resp.status_code >= 300:
        raise DataError(f"Vercel upload failed ({resp.status_code}): {resp.text[:300]}")
    # The short name.vercel.app address may belong to someone else, so report the
    # project's own production domain (or the one set in config).
    if vc.get("url"):
        return vc["url"]
    info = resp.json() if resp.text else {}
    aliases = [a for a in info.get("alias") or [] if not a.startswith(project + "-git-")]
    if aliases:
        return "https://" + sorted(aliases, key=len)[0]
    return "https://" + info.get("url", f"{project}.vercel.app")
