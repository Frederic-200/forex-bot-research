import pytest

from bot.config import VALID_BROKERS, ConfigError, load_settings


def test_defaults_to_sandbox(config_dir):
    settings = load_settings(env={}, config_dir=config_dir)
    assert settings.mode == "sandbox"
    assert settings.is_live is False
    assert settings.confirm_live is False
    # The owner switches this file between paper and ctrader, so no single value is pinned.
    assert settings.broker in VALID_BROKERS
    assert "EURUSD" in settings.symbols


def test_live_mode_reads_live_file(config_dir):
    settings = load_settings(env={"MODE": "live"}, config_dir=config_dir)
    assert settings.is_live is True
    assert settings.broker == "ctrader"
    # The shipped allowlist is empty, so live cannot start by default.
    assert settings.allowed_account_ids == ()


def test_invalid_mode_is_rejected(config_dir):
    with pytest.raises(ConfigError):
        load_settings(env={"MODE": "production"}, config_dir=config_dir)


@pytest.mark.parametrize("value", ["", "no", "true", "1", "y", "YES PLEASE"])
def test_only_exact_yes_confirms_live(config_dir, value):
    settings = load_settings(env={"CONFIRM_LIVE": value}, config_dir=config_dir)
    assert settings.confirm_live is False


def test_yes_confirms_live(config_dir):
    settings = load_settings(env={"CONFIRM_LIVE": "yes"}, config_dir=config_dir)
    assert settings.confirm_live is True


def test_risk_limits_loaded(config_dir):
    risk = load_settings(env={}, config_dir=config_dir).risk
    assert risk.fixed_lot == 0.01
    assert risk.max_open_positions == 2
    assert risk.max_positions_per_symbol == 1
    assert risk.require_stop_loss is True
    assert risk.daily_max_losing_trades == 3
    assert risk.max_drawdown_pct == 10.0


def test_secrets_are_not_in_repr(config_dir):
    env = {"CTRADER_CLIENT_SECRET": "super-secret-value"}
    settings = load_settings(env=env, config_dir=config_dir)
    assert settings.credentials["CTRADER_CLIENT_SECRET"] == "super-secret-value"
    assert "super-secret-value" not in repr(settings)


def test_missing_config_dir_is_an_error(tmp_path):
    with pytest.raises(ConfigError):
        load_settings(env={}, config_dir=tmp_path)
