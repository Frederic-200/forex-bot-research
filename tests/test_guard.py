from dataclasses import replace

import pytest

from bot.brokers.base import AccountInfo
from bot.config import load_settings
from bot.guard import ModeGuardError, preflight, verify_account

DEMO = AccountInfo(account_id="D-1", is_live=False, balance=100.0, currency="USD")
LIVE = AccountInfo(account_id="L-1", is_live=True, balance=100.0, currency="USD")


@pytest.fixture
def sandbox(config_dir):
    return load_settings(env={}, config_dir=config_dir)


@pytest.fixture
def live(config_dir):
    settings = load_settings(
        env={"MODE": "live", "CONFIRM_LIVE": "yes"}, config_dir=config_dir
    )
    return replace(settings, allowed_account_ids=("L-1",))


def test_sandbox_with_demo_account_passes(sandbox):
    preflight(sandbox)
    verify_account(sandbox, DEMO)


def test_sandbox_refuses_live_account(sandbox):
    with pytest.raises(ModeGuardError):
        verify_account(sandbox, LIVE)


def test_live_passes_when_all_three_agree(live):
    preflight(live)
    verify_account(live, LIVE)


def test_live_requires_confirmation(live):
    with pytest.raises(ModeGuardError):
        preflight(replace(live, confirm_live=False))


def test_live_requires_allowlist(live):
    with pytest.raises(ModeGuardError):
        preflight(replace(live, allowed_account_ids=()))


def test_live_refuses_paper_broker(live):
    with pytest.raises(ModeGuardError):
        preflight(replace(live, broker="paper"))


def test_live_refuses_demo_account(live):
    with pytest.raises(ModeGuardError):
        verify_account(live, DEMO)


def test_live_refuses_account_not_in_allowlist(live):
    other = AccountInfo(account_id="L-999", is_live=True, balance=1.0, currency="USD")
    with pytest.raises(ModeGuardError):
        verify_account(live, other)


def test_shipped_live_config_cannot_start(config_dir):
    # With the repo's own files, even MODE=live + CONFIRM_LIVE=yes is refused
    # because the allowlist ships empty.
    settings = load_settings(
        env={"MODE": "live", "CONFIRM_LIVE": "yes"}, config_dir=config_dir
    )
    with pytest.raises(ModeGuardError):
        preflight(settings)
