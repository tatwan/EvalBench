import json
from pathlib import Path


def test_the_server_says_that_it_is_there(client):
    assert client.get("/api/alive").json() == {"ok": True}


def test_a_start_that_fails_does_not_leave_the_pages_running_alone():
    """With an old server still on the port, the pages started without one and waited for ever."""
    scripts = json.loads((Path(__file__).parents[1] / "package.json").read_text())["scripts"]
    assert "--kill-others-on-fail" in scripts["dev"]
