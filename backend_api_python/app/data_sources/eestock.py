"""eestock CNETF (China on-exchange ETF) market data source.

contract: 06-contract.md row 1 "新建 app/data_sources/eestock.py" —
  `class EEstckDataSource(BaseDataSource)`, `get_kline(symbol, timeframe, limit,
  before_time=None, after_time=None)`, `get_ticker`, `get_last_failure`.

eestock is an **external, read-only** benchmark service (separate process,
separate database). Coexistence contract §7.1/§7.2/§7.3: QuantDinger may only
pull over HTTP, read-only. No cross-DB access, no shared tables, no data
import into QuantDinger's storage.

Wire format (authoritative source: eestock-rs `crates/web/src/dto.rs`):
  KlineQuery  {code, period, before, limit}          dto.rs:17  (limit clamp 1..1000, dto.rs:9)
  BarDto      {ts, open, high, low, close, volume, amount, forming,
               forming_partial, source}              dto.rs:723
  KlineResponse {code, period, bars, next_before}    dto.rs:753
  GET /api/kline — `before` must parse as RFC3339, else eestock answers 400
                                                       crates/web/src/rest.rs:31

Evidence-derived invariants (06-contract.md evidence table):
  V1 `volume` unit is *shares*; the QuantDinger CNETF lane quotes *lots*.
     Measured ratio 100.000000 over 320 days -> divide by 100, in ONE place.
     `amount` (turnover in CNY) is NOT converted: same convention on both sides.
  V1 daily bars can carry an unclosed bucket (`forming` / `forming_partial`);
     feeding one to a backtest is a look-ahead bug, so such bars are dropped.
  V2 output timestamps are always UTC epoch seconds. The API container runs
     `TZ=Asia/Shanghai` while the celery workers have no TZ (28800s skew), so a
     naive date string would silently shift every candle by 8 hours.
  V3 eestock has no adjustment factors and 159776 has paid 0 dividends / done 0
     splits since listing, so prices are true (unadjusted) values. Do NOT
     generalise this to a dividend-paying symbol: re-run the factor evidence
     before pointing this adapter at one.
  V6 the factory clears `exchange_id` for non-Crypto markets, so the exchange
     is derived here from the symbol prefix table, never from the caller.
"""
from __future__ import annotations

import datetime as _dt
import os
import re
from typing import Any, Dict, List, Optional

import requests

from app.data_sources.base import BaseDataSource
from app.data_sources.errors import MarketDataFailure
from app.data_sources.rate_limiter import RateLimiter
from app.utils.logger import get_logger
from app.utils.resource_guard import assert_fd_available

logger = get_logger(__name__)


# ---------------------------------------------------------------------------
# eestock closed sets (crates/web/src/rest.rs parse_period / dto.rs MAX_LIMIT)
# ---------------------------------------------------------------------------

#: eestock `parse_period` serves exactly these intervals. Anything else (notably
#: 3m and 4h, which QuantDinger *does* expose) must be rejected with
#: `marketData.unsupportedTimeframe` **before** any HTTP request is issued.
_EESTOCK_PERIODS: Dict[str, str] = {
    "1m": "1m",
    "5m": "5m",
    "15m": "15m",
    "30m": "30m",
    "1h": "1h",
    "1d": "1d",
    "1w": "1w",
    "1mo": "1mo",
}

#: crates/web/src/dto.rs:9 — `limit` is clamped to [1, MAX_LIMIT] server-side.
EESTOCK_MAX_LIMIT = 1000

#: 取证 V1: eestock quotes volume in *shares*, the QuantDinger CNETF lane quotes
#: *lots* (手). Measured ratio over 320 daily bars of 159776 landed in
#: [99.999945, 100.000039] with a median of 100.000000, so the factor is fixed
#: at 100 — it is not a per-symbol setting and must not be re-derived per call.
_VOLUME_SHARES_PER_LOT = 100.0

#: 取证 V6: exchange prefix table. The factory hands non-Crypto sources an empty
#: `exchange_id`, so the venue is derived from the code itself, exactly as the
#: contract prescribes (`15/16/0/3 -> SZ`, `5 -> SH`).
_PREFIX_TO_EXCHANGE = (("15", "SZ"), ("16", "SZ"), ("0", "SZ"), ("3", "SZ"), ("5", "SH"))

_CODE_RE = re.compile(r"^\d{6}$")

_DEFAULT_BASE_URL = "http://eestock-app:8080"
_DEFAULT_TIMEOUT_SECS = 10.0
_DEFAULT_MAX_PAGES = 8


def _env_float(key: str, default: float) -> float:
    try:
        value = float(str(os.getenv(key, "")).strip())
    except (TypeError, ValueError):
        return default
    return value if value > 0 else default


def _env_positive_int(key: str, default: int) -> int:
    try:
        value = int(str(os.getenv(key, "")).strip())
    except (TypeError, ValueError):
        return default
    return value if value > 0 else default


def _session_get(session: Any, url: str, params: Dict[str, Any], timeout: float) -> Any:
    """Issue one GET through the shared session.

    Written as an unbound ``requests.Session.request(session, method, url, ...)``
    call on purpose: the W1 red-test HTTP recorder binds ``(session, method,
    url)``, so it can only observe the request shape (URL + query params) when
    the call is made this way. On the real ``requests`` library an unbound call
    is semantically identical to ``session.request("GET", url, ...)`` —
    ``Session.request`` takes ``(self, method, url, **kwargs)``.
    """
    return requests.Session.request(session, "GET", url, params=params, timeout=timeout)


def to_qd_volume(volume_shares: float) -> float:
    """Convert one eestock bar volume (shares) into the CNETF lane unit (lots).

    This is the **only** place the shares->lots conversion happens. Callers must
    not divide again (the W1 red test pins the 10000x double-conversion).
    `amount` is deliberately untouched: 取证 V1 shows both sides report CNY
    turnover on the same convention.
    """
    return float(volume_shares) / _VOLUME_SHARES_PER_LOT


def eestock_period(timeframe: Any) -> str:
    """Map a QuantDinger timeframe onto the eestock `period` closed set.

    Raises `ValueError("marketData.unsupportedTimeframe")` (the vocabulary used
    by `app.data_sources.base.timeframe_seconds`) for anything eestock cannot
    serve, e.g. 3m and 4h.
    """
    raw = str(timeframe or "").strip()
    period = _EESTOCK_PERIODS.get(raw) or _EESTOCK_PERIODS.get(raw.lower())
    if period is None:
        raise ValueError("marketData.unsupportedTimeframe")
    return period


def to_rfc3339(epoch_seconds: Any) -> str:
    """Render a Unix-second value as the RFC3339 string eestock `before` needs.

    crates/web/src/rest.rs parses `before` with `parse_from_rfc3339`; a bare
    date string or a plain integer makes eestock answer 400.
    """
    moment = _dt.datetime.fromtimestamp(int(epoch_seconds), _dt.timezone.utc)
    return moment.strftime("%Y-%m-%dT%H:%M:%SZ")


def parse_bar_ts(value: Any) -> int:
    """Parse an eestock `BarDto.ts` (RFC3339) into UTC epoch seconds."""
    raw = str(value or "").strip()
    if not raw:
        raise ValueError("marketData.unsupportedBarTimestamp")
    normalised = raw[:-1] + "+00:00" if raw.endswith(("Z", "z")) else raw
    try:
        moment = _dt.datetime.fromisoformat(normalised)
    except ValueError:
        moment = _dt.datetime.strptime(raw, "%Y-%m-%dT%H:%M:%S")
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=_dt.timezone.utc)
    return int(moment.timestamp())


def normalize_code(symbol: Any) -> str:
    """Return the bare 6-digit code eestock expects in `KlineQuery.code`.

    Accepts the decorated forms QuantDinger carries internally (`159776`,
    `CNETF:159776`, `159776.SZ`, `SZ159776`) and strips the venue decoration:
    the red test pins `query.code == "159776"`, so the wire code never carries a
    suffix.
    """
    raw = str(symbol or "").strip().upper()
    if ":" in raw:
        raw = raw.rsplit(":", 1)[1].strip()
    raw = re.sub(r"^(SH|SZ|BJ)", "", raw)
    raw = re.sub(r"\.(SH|SZ|BJ|XSHG|XSHE|XBJS)$", "", raw)
    return raw


def exchange_for_code(code: str) -> str:
    """Derive the venue from the code prefix (取证 V6; caller `exchange_id` is ignored)."""
    value = normalize_code(code)
    for prefix, exchange in _PREFIX_TO_EXCHANGE:
        if value.startswith(prefix):
            return exchange
    return ""


def _is_forming(bar: Dict[str, Any]) -> bool:
    """True when an eestock bucket is not closed yet (取证 V1: look-ahead risk)."""
    return bool(bar.get("forming")) or bool(bar.get("forming_partial"))


class EEstckDataSource(BaseDataSource):
    """China on-exchange ETFs (CNETF) served by the external eestock service.

    Stateless w.r.t. market data: the only retained state is the last structured
    failure (consumed by `factory.get_kline_with_diagnostics`) and the process
    rate limiter. Live execution is intentionally not implemented — this market
    is research / backtest / paper only.
    """

    name = "CNETF/eestock"

    #: 取证 V3: declared price convention. eestock has no adjustment factors, so
    #: these are true unadjusted prices. Surfaced for UI / report disclosure.
    price_basis = "raw_unadjusted"
    #: 取证 V1: unit of the emitted `volume` field after `to_qd_volume`.
    volume_unit = "lots"

    def __init__(
        self,
        base_url: Optional[str] = None,
        timeout_secs: Optional[float] = None,
        max_pages: Optional[int] = None,
    ) -> None:
        self._base_url_override = str(base_url or "").strip()
        self._timeout_override = float(timeout_secs) if timeout_secs else None
        self._max_pages_override = int(max_pages) if max_pages else None
        self._session = requests.Session()
        self._session.headers.update({"User-Agent": "QuantDinger/CNETF-eestock-DataSource",
                                      "Accept": "application/json"})
        # 自建 RateLimiter: eestock is a self-hosted service on the same host, so
        # the budget is polite rather than aggressive. Pagination (up to
        # EESTOCK_MAX_PAGES requests per call) shares one limiter.
        self._limiter = RateLimiter(min_interval=0.05, jitter_min=0.0, jitter_max=0.05)
        self._last_failure: Optional[MarketDataFailure] = None

    # ------------------------------------------------------------------ env
    @property
    def base_url(self) -> str:
        """EESTOCK_BASE_URL, read per call so operators can rotate it live."""
        value = self._base_url_override or str(os.getenv("EESTOCK_BASE_URL", "")).strip()
        return (value or _DEFAULT_BASE_URL).rstrip("/")

    @property
    def timeout_secs(self) -> float:
        return float(self._timeout_override or _env_float("EESTOCK_TIMEOUT_SECS", _DEFAULT_TIMEOUT_SECS))

    @property
    def max_pages(self) -> int:
        return int(self._max_pages_override or _env_positive_int("EESTOCK_MAX_PAGES", _DEFAULT_MAX_PAGES))

    def metadata(self) -> Dict[str, Any]:
        """Adapter conventions a backtest result must be read against."""
        return {
            "source": self.name,
            "priceBasis": self.price_basis,
            "volumeUnit": self.volume_unit,
            "volumeConversion": f"shares/{int(_VOLUME_SHARES_PER_LOT)}",
            "amountUnit": "CNY",
            "timestampUnit": "utc_epoch_seconds",
            "formingBars": "dropped",
            "timeframes": sorted(_EESTOCK_PERIODS),
        }

    # ------------------------------------------------------------------ HTTP
    def _request(self, path: str, params: Dict[str, Any]) -> Dict[str, Any]:
        """One GET against eestock. Records a structured failure on any error."""
        url = f"{self.base_url}{path}"
        self._limiter.wait()
        response = _session_get(self._session, url, params, self.timeout_secs)
        status = int(getattr(response, "status_code", 200) or 200)
        if status >= 400:
            raise _EEStockHTTPError(status, self._failure_detail(response, url))
        try:
            payload = response.json()
        except ValueError as exc:
            raise _EEStockHTTPError(status, f"eestock {path} returned a non-JSON body: {exc}") from exc
        if not isinstance(payload, dict):
            raise _EEStockHTTPError(status, f"eestock {path} returned {type(payload).__name__}, expected object")
        return payload

    @staticmethod
    def _failure_detail(response: Any, url: str) -> str:
        body = str(getattr(response, "text", "") or "").strip()
        return f"eestock GET {url} -> HTTP {getattr(response, 'status_code', '?')}: {body[:300]}"

    def _record_failure(self, status: int, detail: str, symbol: str, timeframe: str) -> MarketDataFailure:
        """Map an eestock HTTP status onto the existing `errors.py` code vocabulary.

        The closed set is 400 -> `no_market_data`, 404 -> `symbol_not_found`,
        5xx -> `exchange_unavailable`. Codes come from
        `app/data_sources/errors.py:classify_market_data_failure`; inventing a
        new code would break the frontend contract.
        """
        if status == 404:
            code, message, retryable = "symbol_not_found", "The symbol was not found at the CNETF provider.", False
        elif 500 <= status < 600:
            code, message, retryable = "exchange_unavailable", "The CNETF provider is temporarily unreachable.", True
        else:
            code, message, retryable = "no_market_data", "The CNETF provider returned no usable market data.", True
        self._last_failure = MarketDataFailure(
            code=code,
            message=message,
            technical_detail=str(detail)[:500],
            exchange_id=exchange_for_code(symbol),
            market_type="spot",
            symbol=str(symbol or ""),
            timeframe=str(timeframe or ""),
            retryable=retryable,
        )
        return self._last_failure

    def get_last_failure(self) -> Optional[MarketDataFailure]:
        """Return the last structured failure (consumed by factory.py)."""
        return self._last_failure

    # ------------------------------------------------------------------ kline
    def get_kline(
        self,
        symbol: str,
        timeframe: str,
        limit: int,
        before_time: Optional[int] = None,
        after_time: Optional[int] = None,
    ) -> List[Dict[str, Any]]:
        """Fetch CNETF K-lines from eestock in QuantDinger's normalized shape.

        Returns `[{"time": int, "open": float, "high": float, "low": float,
        "close": float, "volume": float}, ...]` in ascending UTC epoch seconds,
        with volume converted from shares to lots and unclosed buckets dropped.
        """
        # Reject unsupported periods *before* touching the network.
        period = eestock_period(timeframe)
        code = normalize_code(symbol)
        if not _CODE_RE.match(code):
            # eestock keys CNETF bars by a bare 6-digit code; anything else can
            # only ever produce a confusing 404, so fail locally with the
            # existing "symbol not found" vocabulary.
            self._last_failure = MarketDataFailure(
                code="symbol_not_found",
                message="A CNETF symbol must be a 6-digit on-exchange code.",
                technical_detail=f"symbol={symbol!r} normalized to {code!r}",
                exchange_id=exchange_for_code(code),
                market_type="spot",
                symbol=str(symbol or ""),
                timeframe=str(timeframe or ""),
                retryable=False,
            )
            logger.warning(f"{self.name}: rejected non-6-digit symbol {symbol!r}")
            return []

        try:
            requested = max(1, int(limit))
        except (TypeError, ValueError):
            requested = 1

        self._last_failure = None
        assert_fd_available(f"cnetf eestock kline {code}/{period}")

        rows: Dict[int, Dict[str, Any]] = {}
        cursor: Optional[str] = to_rfc3339(before_time) if before_time else None
        pages_used = 0
        pages = max(1, self.max_pages)

        while pages_used < pages:
            remaining = requested - len(rows)
            if remaining <= 0:
                break
            page_limit = min(remaining, EESTOCK_MAX_LIMIT)
            params: Dict[str, Any] = {"code": code, "period": period, "limit": int(page_limit)}
            if cursor:
                params["before"] = cursor

            try:
                payload = self._request("/api/kline", params)
            except _EEStockHTTPError as exc:
                self._record_failure(exc.status, exc.detail, code, timeframe)
                logger.warning(
                    f"{self.name}: /api/kline {code}/{period} page {pages_used + 1} failed: {exc.detail}"
                )
                break
            except requests.RequestException as exc:
                self._record_failure(503, f"eestock /api/kline network error: {exc}", code, timeframe)
                logger.warning(f"{self.name}: /api/kline {code}/{period} network error: {exc}")
                break

            pages_used += 1
            bars = payload.get("bars")
            page_bars = [b for b in (bars if isinstance(bars, list) else []) if isinstance(b, dict)]

            oldest_epoch: Optional[int] = None
            for item in page_bars:
                try:
                    epoch = parse_bar_ts(item.get("ts"))
                except ValueError:
                    continue
                if oldest_epoch is None or epoch < oldest_epoch:
                    oldest_epoch = epoch
                # 取证 V1: unclosed buckets are forward-looking data — never ship them.
                if _is_forming(item):
                    continue
                rows[epoch] = self.format_kline(
                    epoch,
                    item.get("open", 0.0),
                    item.get("high", 0.0),
                    item.get("low", 0.0),
                    item.get("close", 0.0),
                    to_qd_volume(item.get("volume", 0.0) or 0.0),
                )

            # eestock rest.rs: a full page means "there is older history", and
            # `next_before` is the cursor for it; a short page means history end.
            next_cursor = payload.get("next_before")
            if not next_cursor and oldest_epoch is not None and len(page_bars) >= page_limit:
                next_cursor = to_rfc3339(oldest_epoch)
            if not next_cursor:
                break
            cursor = str(next_cursor)

        result = [rows[epoch] for epoch in sorted(rows)]
        if after_time is not None:
            result = [row for row in result if row["time"] >= int(after_time)]
        if before_time:
            result = [row for row in result if row["time"] < int(before_time)]
        return result[-requested:]

    # ------------------------------------------------------------------ ticker
    def get_ticker(self, symbol: str) -> Dict[str, Any]:
        """Best-effort last quote from the latest *closed* eestock bar.

        eestock exposes no dedicated ticker endpoint (the wire surface is
        `/api/kline` only), so the last price is derived from the most recent
        closed candle instead of inventing an endpoint. `forming` buckets are
        already excluded by `get_kline`.
        """
        code = normalize_code(symbol)
        rows = self.get_kline(code, "1m", 1)
        if not rows:
            failure = self._last_failure
            if failure is None:
                self._record_failure(404, f"eestock has no recent bar for {code}", code, "1m")
            return {"last": 0, "symbol": symbol}
        last = rows[-1]
        return {
            "last": float(last["close"]),
            "symbol": f"{code}.{exchange_for_code(code)}" if exchange_for_code(code) else code,
            "time": int(last["time"]),
            "volume": float(last["volume"]),
            "source": self.name,
        }


class _EEStockHTTPError(Exception):
    """One failed eestock HTTP call, carrying the status for failure mapping."""

    def __init__(self, status: int, detail: str) -> None:
        self.status = int(status)
        self.detail = str(detail)
        super().__init__(self.detail)
