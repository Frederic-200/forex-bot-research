"""Load settings from environment variables and the YAML files in config/.

Secrets (broker credentials) come only from environment variables.
The YAML files hold non-secret settings and are safe to commit.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Mapping

import yaml

SANDBOX = "sandbox"
LIVE = "live"
VALID_MODES = (SANDBOX, LIVE)
VALID_BROKERS = ("paper", "ctrader")
VALID_STRATEGIES = ("sma_cross",)


class ConfigError(Exception):
    """Raised when settings are missing or invalid."""


@dataclass(frozen=True)
class RiskLimits:
    fixed_lot: float
    max_open_positions: int
    max_positions_per_symbol: int
    require_stop_loss: bool
    daily_max_losing_trades: int
    max_drawdown_pct: float


@dataclass(frozen=True)
class Settings:
    mode: str
    confirm_live: bool
    broker: str
    symbols: tuple[str, ...]
    timeframes: tuple[str, ...]
    heartbeat_seconds: int
    allowed_account_ids: tuple[str, ...]
    risk: RiskLimits
    paper_starting_balance: float = 100.0
    paper_currency: str = "USD"
    # Strategy the bot runs on closed bars, or None to trade nothing by itself
    strategy: str | None = None
    # Secrets are kept out of repr so they never land in logs.
    credentials: Mapping[str, str] = field(default_factory=dict, repr=False)

    @property
    def is_live(self) -> bool:
        return self.mode == LIVE


def _read_yaml(path: Path) -> dict:
    if not path.is_file():
        raise ConfigError(f"Config file not found: {path}")
    with path.open("r", encoding="utf-8") as handle:
        data = yaml.safe_load(handle) or {}
    if not isinstance(data, dict):
        raise ConfigError(f"Config file must contain a mapping: {path}")
    return data


def _require(data: dict, key: str, source: Path):
    if key not in data:
        raise ConfigError(f"Missing '{key}' in {source}")
    return data[key]


def load_risk(config_dir: Path) -> RiskLimits:
    path = config_dir / "risk.yaml"
    data = _read_yaml(path)
    limits = RiskLimits(
        fixed_lot=float(_require(data, "fixed_lot", path)),
        max_open_positions=int(_require(data, "max_open_positions", path)),
        max_positions_per_symbol=int(_require(data, "max_positions_per_symbol", path)),
        require_stop_loss=bool(_require(data, "require_stop_loss", path)),
        daily_max_losing_trades=int(_require(data, "daily_max_losing_trades", path)),
        max_drawdown_pct=float(_require(data, "max_drawdown_pct", path)),
    )
    if limits.fixed_lot <= 0:
        raise ConfigError("fixed_lot must be greater than 0")
    if limits.max_open_positions < 1 or limits.max_positions_per_symbol < 1:
        raise ConfigError("position limits must be at least 1")
    if not 0 < limits.max_drawdown_pct <= 100:
        raise ConfigError("max_drawdown_pct must be between 0 and 100")
    return limits


def load_settings(
    env: Mapping[str, str] | None = None,
    config_dir: str | Path | None = None,
) -> Settings:
    """Build Settings. Defaults to sandbox when MODE is not set."""
    env = os.environ if env is None else env
    config_dir = Path(config_dir or env.get("CONFIG_DIR", "config"))

    mode = env.get("MODE", SANDBOX).strip().lower()
    if mode not in VALID_MODES:
        raise ConfigError(f"MODE must be one of {VALID_MODES}, got '{mode}'")

    # Only the exact word "yes" confirms live trading.
    confirm_live = env.get("CONFIRM_LIVE", "").strip().lower() == "yes"

    path = config_dir / f"{mode}.yaml"
    data = _read_yaml(path)

    broker = str(_require(data, "broker", path)).strip().lower()
    if broker not in VALID_BROKERS:
        raise ConfigError(f"broker must be one of {VALID_BROKERS}, got '{broker}'")

    symbols = tuple(str(s).upper() for s in _require(data, "symbols", path))
    if not symbols:
        raise ConfigError(f"'symbols' in {path} must not be empty")

    strategy = data.get("strategy")
    if strategy is not None:
        strategy = str(strategy).strip().lower()
        if strategy not in VALID_STRATEGIES:
            raise ConfigError(f"strategy must be one of {VALID_STRATEGIES}, got '{strategy}'")

    credentials = {
        key: env[key]
        for key in (
            "CTRADER_CLIENT_ID",
            "CTRADER_CLIENT_SECRET",
            "CTRADER_ACCESS_TOKEN",
            "CTRADER_REFRESH_TOKEN",
            "CTRADER_ACCOUNT_ID",
        )
        if env.get(key)
    }

    return Settings(
        mode=mode,
        confirm_live=confirm_live,
        broker=broker,
        symbols=symbols,
        timeframes=tuple(str(t).upper() for t in data.get("timeframes", [])),
        heartbeat_seconds=int(data.get("heartbeat_seconds", 60)),
        allowed_account_ids=tuple(str(a) for a in data.get("allowed_account_ids", [])),
        risk=load_risk(config_dir),
        paper_starting_balance=float(data.get("paper_starting_balance", 100.0)),
        paper_currency=str(data.get("paper_currency", "USD")),
        strategy=strategy,
        credentials=credentials,
    )
