"""The laptop self-check must stay offline, keep sim trades out of the real
journal, and never echo a secret it reads from .env."""
from __future__ import annotations

from maya import selfcheck


def test_child_runs_drop_inherited_maya_and_key_variables(monkeypatch):
    # A shell left in live mode must not turn the self-check's sim run live.
    monkeypatch.setenv("MAYA_MODE", "live")
    monkeypatch.setenv("MAYA_LIVE_CONFIRM", "I_UNDERSTAND_THE_RISK")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "invented-not-a-key")
    monkeypatch.setenv("LANGSMITH_API_KEY", "invented-not-a-key")
    env = selfcheck.safe_env()
    assert env["MAYA_MODE"] == "sim"
    assert "MAYA_LIVE_CONFIRM" not in env
    assert "ANTHROPIC_API_KEY" not in env and "LANGSMITH_API_KEY" not in env
    assert env["MAYA_API_ENABLED"] == "false" and env["MAYA_LLM_ENABLED"] == "false"


def test_no_dotenv_means_sim(tmp_path):
    r = selfcheck.check_dotenv(tmp_path)
    assert r.ok and "sim" in r.detail


def test_dotenv_secrets_are_named_never_printed(tmp_path):
    (tmp_path / ".env").write_text(
        "MAYA_MODE=testnet\nMAYA_VENUE=hyperliquid\n"
        "BINANCE_API_SECRET=invented-secret-value\nMAYA_TELEGRAM_BOT_TOKEN=\n",
        encoding="utf-8")
    r = selfcheck.check_dotenv(tmp_path)
    assert r.ok
    assert "MAYA_MODE=testnet" in r.detail and "BINANCE_API_SECRET" in r.detail
    assert "invented-secret-value" not in r.detail
    assert "MAYA_TELEGRAM_BOT_TOKEN" not in r.detail       # blank is not "set"


def test_armed_live_dotenv_is_flagged(tmp_path):
    (tmp_path / ".env").write_text(
        "MAYA_MODE=live\nMAYA_LIVE_CONFIRM=I_UNDERSTAND_THE_RISK\n", encoding="utf-8")
    r = selfcheck.check_dotenv(tmp_path)
    assert not r.ok and not r.required
    assert "real money" in r.detail


def test_a_required_failure_means_not_ready():
    text = selfcheck.render([selfcheck.Result("x", False, True, "broke"),
                             selfcheck.Result("y", False, False, "optional")])
    assert "NOT READY: 1 required" in text and "[FAIL] x" in text and "[warn] y" in text
