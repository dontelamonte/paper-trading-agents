import json

import pytest

from paper_agents import publish as pub
from paper_agents.core.http import DataError


def test_publish_requires_token(tmp_path, monkeypatch):
    monkeypatch.delenv("VERCEL_TOKEN", raising=False)
    f = tmp_path / "d.html"
    f.write_text("<html></html>")
    with pytest.raises(DataError):
        pub.publish(str(f), {})


def test_publish_sends_production_deploy(tmp_path, monkeypatch):
    sent = {}

    class Resp:
        status_code = 200
        text = "{}"

        def json(self):
            return {"url": "p-abc123.vercel.app", "alias": ["p-lyart.vercel.app", "p-donte-projects.vercel.app"]}

    def fake_post(url, params=None, json=None, timeout=None, headers=None):
        sent.update(url=url, params=params, body=json, headers=headers)
        return Resp()
    monkeypatch.setattr(pub.requests, "post", fake_post)
    f = tmp_path / "d.html"
    f.write_text("<html>hi</html>")
    url = pub.publish(str(f), {"vercel": {"token": "t", "project": "p", "team_id": "team_x"}})
    assert url == "https://p-lyart.vercel.app"
    assert sent["body"]["target"] == "production" and sent["body"]["files"][0]["file"] == "index.html"
    assert sent["params"] == {"teamId": "team_x"} and sent["headers"]["Authorization"] == "Bearer t"
