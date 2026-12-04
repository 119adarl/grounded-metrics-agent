import pytest

from gma import cli
from gma.agent import Agent


@pytest.fixture
def no_credentials(monkeypatch, tmp_path):
    for name in ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN", "ANTHROPIC_PROFILE", "ANTHROPIC_CONFIG_DIR"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("HOME", str(tmp_path))  # no saved login either
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
    monkeypatch.setattr(Agent, "ask", lambda *a, **k: pytest.fail("the agent must not run without credentials"))
    return tmp_path


def test_ask_without_credentials_exits_with_one_line(no_credentials, capsys):
    db_path = str(no_credentials / "metrics.db")
    assert cli.main(["--db", db_path, "seed"]) == 0
    capsys.readouterr()
    assert cli.main(["--db", db_path, "ask", "How many PRs did acme/web merge in Q1 2026?"]) == 2
    out, err = capsys.readouterr()
    assert out == "" and err.strip() == cli.NO_CREDENTIALS and "Traceback" not in err


def test_live_eval_without_credentials_exits_with_one_line(no_credentials, capsys):
    assert cli.main(["eval", "--live"]) == 2
    out, err = capsys.readouterr()
    assert out == "" and err.strip() == cli.NO_CREDENTIALS
