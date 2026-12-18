"""Small HTTP helper with retries. All data sources used here are public and need no API key."""
import time

import requests

USER_AGENT = "paper-trading-agents/0.1"


class DataError(RuntimeError):
    """Raised when a data source fails or returns something unusable. Agents treat this as a kill switch."""


def get_json(url, params=None, retries=3, timeout=15):
    last = None
    for attempt in range(retries):
        try:
            resp = requests.get(url, params=params, timeout=timeout, headers={"User-Agent": USER_AGENT})
            if resp.status_code == 429:
                time.sleep(2 ** attempt)
                continue
            resp.raise_for_status()
            return resp.json()
        except (requests.RequestException, ValueError) as exc:
            last = exc
            time.sleep(2 ** attempt)
    raise DataError(f"GET {url} failed after {retries} tries: {last}")
