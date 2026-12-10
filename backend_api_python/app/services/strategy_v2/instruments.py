"""Canonical instrument parsing for Strategy API V2."""

from __future__ import annotations

import re
from typing import Any, Mapping

from app.services.market_context import parse_crypto_identifier

from .frequencies import normalize_frequency  # noqa: F401 - public compatibility export
from .models import InstrumentSpec


_MARKETS = {
    "cnstock": "CNStock",
    "usstock": "USStock",
    "hkstock": "HKStock",
    "crypto": "Crypto",
    "forex": "Forex",
    "futures": "Futures",
    "moex": "MOEX",
    # China on-exchange ETFs (contract 06 row 3); data comes from eestock.
    "cnetf": "CNETF",
}
# On-exchange ETF code prefixes (contract 06 row 3: 15/16 -> SZ, 5x -> SH).
_CNETF_PREFIXES = ("15", "16", "51", "52", "56", "58")
# Closed writing set for the CNETF market (debt ledger R107): an ETF-prefixed
# 6-digit code carrying a `.SH`/`.SZ` suffix — with or without a venue prefix —
# used to fall silently into the CNStock lane, where the caller gets no eestock
# truth and no error. Such writings are rejected explicitly by `parse_instrument`
# (ruling R105: a wrong-market answer is more dangerous than an explicit error).
# Group 1 = the bare 6-digit code: it builds the rejection message and, for an
# explicitly-prefixed `CNETF:` instrument, normalises the symbol (eestock only
# accepts the 6-digit code, `crates/web/src/dto.rs` KlineQuery.code, so passing a
# suffix through would be a silent 404).
_CNETF_SUFFIX_RE = re.compile(r"^(?:SH|SZ)?(\d{6})\.(?:SH|SZ)$")
_CRYPTO_MARKET_TYPES = {"spot", "swap"}


class InstrumentParseError(ValueError):
    pass


def parse_instrument(value: object, *, default_market: str = "") -> InstrumentSpec:
    raw = str(value or "").strip()
    if not raw:
        raise InstrumentParseError("strategyV2.instrumentRequired")

    market = _normalize_market(default_market)
    body = raw
    if ":" in raw:
        prefix, candidate = raw.split(":", 1)
        normalized = _normalize_market(prefix)
        if normalized:
            market = normalized
            body = candidate

    exchange_id = ""
    market_type = ""
    raw_symbol = body.rsplit("@", 1)[0] if "@" in body else body
    symbol = _normalize_symbol(raw_symbol)
    if not market:
        # Debt ledger R107: an ETF code written with a venue suffix (`159776.SZ`) used
        # to be inferred into the CNStock lane, which silently returns no eestock truth
        # (ruling R105: a wrong-market answer is more dangerous than an explicit error).
        # Only the *inferred* path is closed: an explicit market keeps the upstream
        # behaviour untouched (contract 06 row 3 illegal-transition column).
        suffix = _CNETF_SUFFIX_RE.match(symbol)
        if suffix and suffix.group(1)[:2] in _CNETF_PREFIXES:
            raise InstrumentParseError(_cnetf_writing_rejected(symbol, suffix.group(1)))
        market = infer_market(symbol)
    elif market == "CNETF":
        # `CNETF:159776.SZ` is the one relaxed form (debt ledger R107): eestock accepts
        # only the bare 6-digit code, so the suffix is normalised away instead of being
        # handed over for a silent 404.
        suffix = _CNETF_SUFFIX_RE.match(symbol)
        if suffix:
            symbol = suffix.group(1)
    if not market:
        raise InstrumentParseError(f"strategyV2.marketUnknown:{raw}")

    if market == "Crypto":
        try:
            symbol, parsed_market_type, parsed_exchange_id = parse_crypto_identifier(body)
        except ValueError as exc:
            raise InstrumentParseError(str(exc)) from exc
        exchange_id = parsed_exchange_id
        market_type = parsed_market_type
        market_type = market_type if market_type in _CRYPTO_MARKET_TYPES else "spot"
    else:
        exchange_id = ""
        market_type = ""
        if market == "HKStock":
            from app.services.openapi_brokers.symbols import equity_symbol

            symbol = equity_symbol(symbol, market)

    return InstrumentSpec(
        market=market,
        symbol=symbol,
        exchange_id=exchange_id,
        market_type=market_type,
        instrument_id=raw,
    )


def instrument_key_from_metadata(item: Mapping[str, Any]) -> str:
    market = str(item.get("market") or "").strip()
    symbol = str(item.get("symbol") or "").strip()
    if market and symbol:
        raw = f"{market}:{symbol}"
        if _normalize_market(market) == "Crypto":
            exchange_id = str(item.get("exchange_id") or "").strip()
            market_type = str(item.get("market_type") or "").strip()
            if exchange_id:
                raw += f"@{exchange_id}"
                if market_type:
                    raw += f":{market_type}"
            elif market_type:
                raw += f"@{market_type}"
        return parse_instrument(raw).key
    fallback = item.get("key") or item.get("instrument_id")
    return parse_instrument(fallback, default_market=market).key if fallback else ""


def infer_market(symbol: str) -> str:
    value = str(symbol or "").strip().upper()
    if not value:
        return ""
    if "/" in value or value.endswith("USDT") or value.endswith("USDC"):
        return "Crypto"
    if value.endswith(".HK") or value.endswith(".XHKG"):
        return "HKStock"
    if value.endswith((".SH", ".SZ", ".BJ", ".XSHG", ".XSHE", ".XBJS")):
        return "CNStock"
    if re.fullmatch(r"\d{6}", value):
        return "CNStock"
    if re.fullmatch(r"(?:SH|SZ)?\d{6}", value) and _strip_venue_prefix(value)[:2] in _CNETF_PREFIXES:
        # Venue-prefixed ETF codes (e.g. SZ159776) resolve to the ETF market.
        # Bare 6-digit codes are already answered by the rule above, so the
        # upstream ``:107`` six-digit default inference stays untouched
        # (contract 06 row 3 illegal-transition column).
        return "CNETF"
    if re.fullmatch(r"[A-Z][A-Z0-9.\-]{0,14}", value):
        return "USStock"
    return ""


def _strip_venue_prefix(value: str) -> str:
    """Drop a leading ``SH``/``SZ`` venue prefix by explicit prefix match.

    Debt ledger R108: the previous `value.lstrip("SHZ")` strips a *character set*,
    not a prefix, so a future venue such as ``BJ`` would silently lose letters.
    """
    return value[2:] if value[:2] in ("SH", "SZ") else value


def _cnetf_writing_rejected(symbol: str, bare_code: str) -> str:
    """Error code for a suffixed ETF writing (debt ledger R107), decidable by prefix."""
    venue = "SZ" if bare_code[:2] in ("15", "16") else "SH"
    return (
        f"strategyV2.cnetfWritingRejected:{symbol}"
        f":use CNETF:{bare_code} or {venue}{bare_code}"
    )


def is_index_reference(value: object) -> bool:
    raw = str(value or "").strip().upper()
    return raw.startswith("INDEX:") or raw.endswith(".XBHS") or raw.endswith(".XSHG_INDEX")


def normalize_index_reference(value: object) -> str:
    raw = str(value or "").strip()
    if raw.upper().startswith("INDEX:"):
        return raw
    upper = raw.upper()
    if upper.endswith(".XBHS"):
        return f"CNStock:{upper[:-5]}.SH"
    return raw


def normalize_pool_reference(value: object) -> str:
    raw = str(value or "").strip()
    if not raw:
        raise InstrumentParseError("strategyV2.universeRequired")
    if raw.upper().startswith("POOL:"):
        raw = raw.split(":", 1)[1]
    return f"POOL:{raw.lower()}"


def _normalize_market(value: object) -> str:
    raw = str(value or "").strip()
    if not raw:
        return ""
    return _MARKETS.get(raw.lower(), raw if raw in _MARKETS.values() else "")


def _normalize_symbol(value: object) -> str:
    raw = str(value or "").strip().upper()
    replacements = {
        ".XSHG": ".SH",
        ".XSHE": ".SZ",
        ".XBJS": ".BJ",
        ".XHKG": ".HK",
    }
    for old, new in replacements.items():
        if raw.endswith(old):
            raw = f"{raw[:-len(old)]}{new}"
            break
    return raw


def _normalize_crypto_symbol(value: object) -> str:
    raw = str(value or "").strip().upper().replace("-", "/").replace("_", "/")
    if "/" not in raw:
        for quote in ("USDT", "USDC", "USD", "BTC", "ETH"):
            if raw.endswith(quote) and len(raw) > len(quote):
                return f"{raw[:-len(quote)]}/{quote}"
    return raw
