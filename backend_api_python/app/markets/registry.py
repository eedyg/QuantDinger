"""Canonical market module registry.

This is the first layer of the modular market architecture.  Market modules
describe what a market is, which data sources make it useful, and which live
execution adapters can route orders for it.  UI visibility still comes from
ENABLED_MARKETS / legacy SHOW_* flags via app.utils.market_visibility.
"""
from __future__ import annotations

import os
import time
from pathlib import Path
from typing import Dict, Iterable, List, Mapping, Optional

from dotenv import dotenv_values

from app.markets.models import DataRequirement, MarketModule
from app.services.broker_market_policy import list_supported_brokers_for_market


MARKET_ORDER = [
    "Crypto",
    "USStock",
    "CNStock",
    "HKStock",
    "Forex",
    "Futures",
    "MOEX",
    "CNETF",
]

_RUNTIME_ENV_CACHE: Dict[str, str] = {}
_RUNTIME_ENV_CACHE_UNTIL = 0.0
_RUNTIME_ENV_CACHE_TTL = 5.0


MARKET_MODULES: Dict[str, MarketModule] = {
    "Crypto": MarketModule(
        key="Crypto",
        label="Crypto",
        description="Digital assets and crypto derivatives.",
        asset_class="crypto",
        symbol_hint="BTC/USDT",
        base_currency="USDT",
        features=["research", "backtest", "paper", "live"],
        data_requirements=[
            DataRequirement(
                key="native_crypto_public",
                label="Native exchange public API",
                setting_keys=["CRYPTO_PUBLIC_DEFAULT_EXCHANGE"],
                required=True,
                purpose="quotes and OHLCV",
            ),
            DataRequirement(
                key="coinglass",
                label="Coinglass",
                setting_keys=["COINGLASS_API_KEY"],
                recommended=True,
                purpose="derivatives metrics",
            ),
            DataRequirement(
                key="cryptoquant",
                label="CryptoQuant",
                setting_keys=["CRYPTOQUANT_API_KEY"],
                purpose="on-chain metrics",
            ),
        ],
        supports={"spot": True, "swap": True, "short": True, "session": "24/7"},
    ),
    "USStock": MarketModule(
        key="USStock",
        label="US Stocks",
        description="US equities and ETFs.",
        asset_class="equity",
        symbol_hint="AAPL",
        base_currency="USD",
        features=["research", "backtest", "paper", "live"],
        data_requirements=[
            DataRequirement(
                key="yfinance",
                label="Yahoo Finance fallback",
                built_in=True,
                purpose="basic quotes and OHLCV",
            ),
            DataRequirement(
                key="finnhub",
                label="Finnhub",
                setting_keys=["FINNHUB_API_KEY"],
                recommended=True,
                purpose="quotes, profiles, and news",
            ),
            DataRequirement(
                key="trading_economics",
                label="Trading Economics",
                setting_keys=["TRADING_ECONOMICS_CLIENT", "TRADING_ECONOMICS_KEY"],
                purpose="economic calendar",
            ),
        ],
        supports={"spot": True, "swap": False, "short": False, "session": "exchange-hours"},
    ),
    "CNStock": MarketModule(
        key="CNStock",
        label="China A-Shares",
        description="Mainland China A-share equities.",
        asset_class="equity",
        symbol_hint="300750",
        base_currency="CNY",
        features=["research", "backtest", "paper"],
        data_requirements=[
            DataRequirement(
                key="akshare",
                label="AkShare fallback",
                built_in=True,
                purpose="quotes and OHLCV",
            ),
            DataRequirement(
                key="twelve_data",
                label="Twelve Data",
                setting_keys=["TWELVE_DATA_API_KEY"],
                purpose="optional K-line enrichment",
            ),
        ],
        supports={"spot": True, "swap": False, "short": False, "session": "exchange-hours"},
    ),
    "HKStock": MarketModule(
        key="HKStock",
        label="Hong Kong Stocks",
        description="Hong Kong equities and ETFs.",
        asset_class="equity",
        symbol_hint="0700.HK",
        base_currency="HKD",
        features=["research", "backtest", "paper"],
        data_requirements=[
            DataRequirement(
                key="yfinance",
                label="Yahoo Finance fallback",
                built_in=True,
                purpose="basic quotes and OHLCV",
            ),
            DataRequirement(
                key="twelve_data",
                label="Twelve Data",
                setting_keys=["TWELVE_DATA_API_KEY"],
                recommended=True,
                purpose="quotes and K-lines",
            ),
        ],
        supports={"spot": True, "swap": False, "short": False, "session": "exchange-hours"},
    ),
    "Forex": MarketModule(
        key="Forex",
        label="Forex",
        description="FX pairs and precious metals for research and backtesting.",
        asset_class="forex",
        symbol_hint="EURUSD",
        base_currency="USD",
        features=["research", "backtest", "paper"],
        data_requirements=[
            DataRequirement(
                key="yfinance",
                label="Yahoo Finance fallback",
                built_in=True,
                purpose="basic quotes and OHLCV",
            ),
            DataRequirement(
                key="twelve_data",
                label="Twelve Data",
                setting_keys=["TWELVE_DATA_API_KEY"],
                recommended=True,
                purpose="FX quotes and K-lines",
            ),
            DataRequirement(
                key="tiingo",
                label="Tiingo",
                setting_keys=["TIINGO_API_KEY"],
                purpose="FX fallback",
            ),
        ],
        supports={"spot": True, "swap": False, "short": False, "session": "24/5"},
    ),
    "Futures": MarketModule(
        key="Futures",
        label="Futures",
        description="Generic futures research market. Live execution is not enabled yet.",
        asset_class="futures",
        symbol_hint="ES",
        base_currency="USD",
        features=["research", "backtest", "paper"],
        data_requirements=[
            DataRequirement(
                key="twelve_data",
                label="Twelve Data",
                setting_keys=["TWELVE_DATA_API_KEY"],
                purpose="futures quotes and K-lines",
            ),
        ],
        supports={"spot": False, "swap": False, "short": True, "session": "exchange-hours"},
    ),
    "MOEX": MarketModule(
        key="MOEX",
        label="MOEX",
        description="Moscow Exchange research market. Live execution is not enabled yet.",
        asset_class="equity",
        symbol_hint="SBER",
        base_currency="RUB",
        features=["research", "paper"],
        data_requirements=[],
        supports={"spot": True, "swap": False, "short": False, "session": "exchange-hours"},
    ),
    # China on-exchange ETFs served by the external eestock service.
    # contract 06 row 4. asset_class="etf" is the cost-convention anchor
    # (04-chain L4-I1); research/backtest/paper only — no live execution face.
    #
    # The declared product taxonomy (debt ledger R117) is the truth source for the
    # three columns the search faces publish.  ``api_family="stock"`` is the
    # repo-established equity family (consumers match it exactly: `stock` /
    # `spot` / `swap` / `reality`; documented in
    # docs/trading/STRATEGY_DEV_GUIDE.md as ``equity / direct_equity / stock``).
    # ``spot`` is the crypto-venue market-data/order family: leaving it here would
    # route CNETF to the crypto execution lane the moment ADR-038 opens.
    # ``eestock`` was rejected (a vendor name inside an API-family vocabulary) and
    # ``cnetf`` was rejected (identical to ``product_type`` = redundant field).
    "CNETF": MarketModule(
        key="CNETF",
        label="China On-Exchange ETFs",
        description="Mainland China on-exchange ETFs via the external eestock service (research & backtest & paper).",
        asset_class="etf",
        symbol_hint="159776",
        base_currency="CNY",
        features=["research", "backtest", "paper"],
        product_type="cnetf",
        api_family="stock",
        data_requirements=[
            DataRequirement(
                key="eestock",
                label="eestock K-line service",
                setting_keys=["EESTOCK_BASE_URL", "EESTOCK_TIMEOUT_SECS", "EESTOCK_MAX_PAGES", "EESTOCK_VOLUME_UNIT"],
                required=True,
                purpose="quotes and OHLCV",
            ),
        ],
        supports={"spot": True, "swap": False, "short": False, "session": "exchange-hours"},
    ),
}


def _backend_env_path() -> Path:
    configured = os.environ.get("QUANTDINGER_ENV_FILE")
    if configured:
        return Path(configured)
    backend_dir = Path(__file__).resolve().parents[2]
    if backend_dir.name == "backend_api_python":
        return backend_dir.parent / ".env"
    return backend_dir / ".env"


def load_runtime_env() -> Dict[str, str]:
    """Return .env values overlaid with process env values."""
    global _RUNTIME_ENV_CACHE, _RUNTIME_ENV_CACHE_UNTIL
    now = time.monotonic()
    if _RUNTIME_ENV_CACHE and now < _RUNTIME_ENV_CACHE_UNTIL:
        return dict(_RUNTIME_ENV_CACHE)

    values: Dict[str, str] = {}
    path = _backend_env_path()
    if path.exists():
        values.update({k: str(v or "") for k, v in dotenv_values(path).items()})
    values.update({k: str(v) for k, v in os.environ.items()})
    _RUNTIME_ENV_CACHE = dict(values)
    _RUNTIME_ENV_CACHE_UNTIL = now + _RUNTIME_ENV_CACHE_TTL
    return values


def clear_runtime_env_cache() -> None:
    global _RUNTIME_ENV_CACHE, _RUNTIME_ENV_CACHE_UNTIL
    _RUNTIME_ENV_CACHE = {}
    _RUNTIME_ENV_CACHE_UNTIL = 0.0


def list_market_keys() -> List[str]:
    return [key for key in MARKET_ORDER if key in MARKET_MODULES]


def market_options() -> List[Dict[str, str]]:
    return [{"value": key, "label": MARKET_MODULES[key].label} for key in list_market_keys()]


#: Legacy ``asset_class`` fallback for the search / product faces (debt ledger R114).
#: Every market that predates CNETF used to get the literal ``"crypto"`` from the
#: hard-coded defaults in ``symbol_search.dedupe_symbol_results`` and
#: ``InstrumentProductProfile``.  Their registry ``asset_class`` (equity / forex /
#: futures) is deliberately **not** promoted to a fallback: the catalog rows of
#: those markets still carry the seed default ``crypto``, so switching the fallback
#: would make the search face disagree with the catalog -- the exact defect class
#: R114 reports.  The W4 dispatch pins "other markets' default behaviour unchanged,
#: byte for byte", so the seven pre-existing markets stay pinned here.
LEGACY_ASSET_CLASS_FALLBACK = "crypto"
LEGACY_ASSET_CLASS_MARKETS = frozenset(
    {"Crypto", "USStock", "CNStock", "HKStock", "Forex", "Futures", "MOEX"}
)


def default_asset_class_for_market(market: str) -> str:
    """Asset class a market's rows fall back to when the row carries none.

    Resolution order: the market module's declared ``asset_class`` (the canonical
    registry declaration, contract 06 row 4), then the legacy literal for the seven
    pre-existing markets and for unknown markets.  CNETF resolves to the registry's
    ``etf``; no call site hard-codes an asset class for it (debt ledger R114).
    """
    key = (market or "").strip()
    if not key or key in LEGACY_ASSET_CLASS_MARKETS:
        return LEGACY_ASSET_CLASS_FALLBACK
    module = MARKET_MODULES.get(key)
    declared = str(getattr(module, "asset_class", "") or "").strip().lower()
    return declared or LEGACY_ASSET_CLASS_FALLBACK


#: Legacy ``(product_type, api_family)`` of every pre-CNETF market (debt ledger R117).
#: Measured on the production catalogue (W5 step 1-D): all 22 180 pre-CNETF rows are
#: ``crypto|spot``.  Promoting that literal to a "derived" value is deliberately not
#: done — the W4 dispatch and the R117 dispatch both pin "other markets' default
#: behaviour unchanged, byte for byte", so the seven markets keep the legacy answer
#: by declaring nothing (empty) and landing on this tuple.
LEGACY_PRODUCT_TAXONOMY = ("crypto", "spot")


def declared_product_taxonomy_for_market(market: str) -> tuple:
    """Registry-declared ``(product_type, api_family)`` of a market, ``("", "")`` when undeclared.

    Declaring a taxonomy changes the default branch of every surface that resolves
    through it, so only markets that must not inherit the crypto/spot seed default
    declare one (today: CNETF).  Callers resolve ``("", "")`` to
    ``LEGACY_PRODUCT_TAXONOMY`` (or their own market-type fallback), which keeps the
    seven pre-CNETF markets byte-identical (debt ledger R117, W5 dispatch 铁律 4).
    """
    module = MARKET_MODULES.get((market or "").strip())
    product_type = str(getattr(module, "product_type", "") or "").strip().lower()
    api_family = str(getattr(module, "api_family", "") or "").strip().lower()
    return product_type, api_family


def _setting_configured(env: Mapping[str, str], key: str) -> bool:
    value = env.get(key)
    if value is None:
        value = os.getenv(key, "")
    return str(value or "").strip() != ""


def _flag(env: Mapping[str, str], name: str, default: str) -> bool:
    return str(env.get(name, default) or default).strip().lower() in ("1", "true", "yes", "on")


def _enabled_from_env(env: Mapping[str, str], market: str) -> bool:
    raw = str(env.get("ENABLED_MARKETS", "") or "").strip()
    if raw:
        allowed = {part.strip() for part in raw.split(",") if part.strip()}
        return market in allowed
    if market == "CNStock":
        return _flag(env, "SHOW_CN_STOCK", "false")
    if market == "HKStock":
        return _flag(env, "SHOW_HK_STOCK", "true")
    return True


def _requirement_status(req: DataRequirement, env: Mapping[str, str]) -> Dict[str, object]:
    configured = bool(req.built_in)
    if req.setting_keys:
        configured = any(_setting_configured(env, key) for key in req.setting_keys)
    return {
        "key": req.key,
        "label": req.label,
        "setting_keys": list(req.setting_keys),
        "required": req.required,
        "recommended": req.recommended,
        "purpose": req.purpose,
        "built_in": req.built_in,
        "configured": configured,
    }


def _status_for(enabled: bool, requirements: Iterable[Dict[str, object]], live_brokers: List[str]) -> str:
    if not enabled:
        return "disabled"
    reqs = list(requirements)
    if any(r.get("required") and not r.get("configured") for r in reqs):
        return "blocked"
    if any(r.get("recommended") and not r.get("configured") for r in reqs):
        return "partial"
    return "ready" if live_brokers or reqs else "partial"


def serialize_market_module(module: MarketModule, env: Optional[Mapping[str, str]] = None) -> Dict[str, object]:
    env_map = env or load_runtime_env()
    enabled = _enabled_from_env(env_map, module.key)
    data_sources = [_requirement_status(req, env_map) for req in module.data_requirements]
    live_brokers = sorted(list_supported_brokers_for_market(module.key))
    return {
        "key": module.key,
        "label": module.label,
        "description": module.description,
        "asset_class": module.asset_class,
        "symbol_hint": module.symbol_hint,
        "base_currency": module.base_currency,
        "enabled": enabled,
        "features": list(module.features),
        "data_sources": data_sources,
        "live_brokers": live_brokers,
        "supports": dict(module.supports),
        "status": _status_for(enabled, data_sources, live_brokers),
    }


def list_market_modules(env: Optional[Mapping[str, str]] = None) -> List[Dict[str, object]]:
    env_map = env or load_runtime_env()
    return [serialize_market_module(MARKET_MODULES[key], env_map) for key in list_market_keys()]
