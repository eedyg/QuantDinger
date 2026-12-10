#!/usr/bin/env python3
"""Seed the CNETF (China on-exchange ETF) catalogue into `qd_market_symbols`.

contract: 06-contract.md row 5 "新建 `scripts/sync_cnetf_symbols.py` | 从 eestock
  `GET /api/symbols` 灌 `qd_market_symbols`（market='CNETF'、asset_class 取 eestock
  `type`、is_active=1；asset 行由触发器生成）| 状态机非法跃迁: 在路由内联写库 = 治理禁止"
  Debt ledger R101: `159776` was 0 rows in the DB *and* in the repo, and every CN
  catalogue row carried the seed default `asset_class='crypto'`. This script is the
  approved write path (a route handler writing the catalogue is governance-forbidden).

Path note (contract wording vs. the container runner): the contract writes
`scripts/sync_cnetf_symbols.py`; in this repo two directories are called `scripts/`,
and the canonical test runner bind-mounts only `backend_api_python` (= `/repo`), so
"the repo root `scripts/`" of the contract is the *mounted* repo root, i.e.
`backend_api_python/scripts/`. See the W2-impl report, "契约措辞级说明".

Source of truth for `asset_class`: the eestock catalogue `type` field
(`crates/web/src/dto.rs` SymbolDto). The mapping below is the only place that turns
a source type into a QuantDinger asset class — the value is **derived per row from
the live response**, never a per-symbol constant. The W2-red test re-runs the script
against the same code with `type=stock` and requires `asset_class` to follow it.

Source of truth for `product_type` / `api_family`: the market module declaration in
`app/markets/registry.py` (contract 06 row 4 = the taxonomy truth source, debt
ledger R117).  The W2 version of this script wrote the literals `'cnetf'`/`'spot'`
into the VALUES clause; `spot` is the crypto-venue market-data/order family, so the
catalogue row — and every face that reads it (`/api/market/assets/search`, the asset
`capabilities` contexts) — published CNETF as a crypto spot product (debt ledger
R117).  Both columns are now read from the registry declaration, and a missing
declaration is an explicit failure (the script refuses to invent taxonomy, exactly
like it refuses to invent `asset_class`).

Failure posture (父层铁律: eestock 不可达必须显式失败):
  - unreachable eestock / non-200 / undecodable payload  -> non-zero exit, no writes
  - requested code absent from the catalogue             -> non-zero exit, no writes
  - `type` missing or outside the mapping                -> non-zero exit, no writes
There is deliberately **no** fallback constant, no partial row, no silent skip.

Connection parameters come from the environment or CLI only; nothing (including any
credential) is stored in this file and the DSN is never printed (only the database
*name* is reported).

Usage:
    python scripts/sync_cnetf_symbols.py                       # default: 159776
    python scripts/sync_cnetf_symbols.py --codes 159776 510300
    EESTOCK_BASE_URL=... DATABASE_URL=postgresql://... python scripts/sync_cnetf_symbols.py
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
from pathlib import Path
from typing import Any, Dict, List, Sequence, Tuple
from urllib.parse import unquote, urlparse

import requests

MARKET = "CNETF"

#: eestock `type` -> QuantDinger `asset_class`.
#: Derived from the eestock closed set (dto.rs: etf/lof/stock/reserved, null=unknown)
#: and the QuantDinger convention (`migrations/20260712_market_symbol_asset_classes.sql`:
#: CNStock/HKStock/USStock => 'equity', venue ETF rows => 'etf'; 06 row 4 declares
#: `MarketModule(key="CNETF", asset_class="etf")`).
EESTOCK_TYPE_TO_ASSET_CLASS: Dict[str, str] = {
    "etf": "etf",
    "lof": "etf",
    "stock": "equity",
}

#: 取证 V6 exchange prefix table (same table as `app/data_sources/eestock.py`).
#: The eestock catalogue has no venue field, so the venue is derived from the code.
_PREFIX_TO_EXCHANGE: Tuple[Tuple[str, str], ...] = (("15", "SZ"), ("16", "SZ"), ("51", "SH"), ("52", "SH"), ("56", "SH"), ("58", "SH"))

_CODE_RE = re.compile(r"^\d{6}$")

_DEFAULT_BASE_URL_ENV = "EESTOCK_BASE_URL"
_DEFAULT_TIMEOUT_ENV = "EESTOCK_TIMEOUT_SECS"
_DEFAULT_TIMEOUT_SECS = 10.0

#: Catalogue endpoints, in contract order. `/api/symbols` is the 06 row 5 source of
#: truth (`crates/web/src/lib.rs:32`, `SymbolsQuery` has no `code` parameter).
#: `/api/instruments?code=` is the shape named by the W2 dispatch note; it is used
#: only when `/api/symbols` answers 404, so an endpoint rename cannot silently turn
#: the seed into "0 rows written".
CATALOG_PATH = "/api/symbols"
CATALOG_PATH_BY_CODE = "/api/instruments"


class SeedError(RuntimeError):
    """Explicit failure: no write, non-zero exit."""


# ---------------------------------------------------------------------------
# eestock catalogue face (read-only HTTP; coexistence contract §7.2)
# ---------------------------------------------------------------------------

def _get_json(session: requests.Session, url: str, timeout: float) -> Any:
    try:
        response = session.get(url, timeout=timeout)
    except requests.RequestException as exc:  # unreachable, DNS, TLS, timeout
        raise SeedError(f"eestock catalogue unreachable at {url}: {exc}") from exc
    if response.status_code == 404:
        raise SeedError(f"eestock catalogue endpoint not found: {url} (404)")
    if response.status_code != 200:
        raise SeedError(f"eestock catalogue returned HTTP {response.status_code} at {url}")
    try:
        return response.json()
    except ValueError as exc:
        raise SeedError(f"eestock catalogue returned non-JSON at {url}") from exc


def _rows_of(payload: Any) -> List[Dict[str, Any]]:
    if isinstance(payload, list):
        return [row for row in payload if isinstance(row, dict)]
    if isinstance(payload, dict):
        for key in ("data", "symbols", "instruments", "items"):
            value = payload.get(key)
            if isinstance(value, list):
                return [row for row in value if isinstance(row, dict)]
        if isinstance(payload.get("code"), str):
            return [payload]
    raise SeedError(f"unexpected eestock catalogue payload shape: {type(payload).__name__}")


def fetch_catalog(session: requests.Session, base_url: str, codes: Sequence[str], timeout: float) -> Tuple[Dict[str, Dict[str, Any]], str]:
    """Fetch the catalogue rows for `codes`; returns ({code: row}, endpoint_used).

    Explicit failure when a code is not registered: the asset class must come from
    the source, and a missing row means we would be writing invented metadata.
    """
    url = f"{base_url}{CATALOG_PATH}"
    try:
        rows = _rows_of(_get_json(session, url, timeout))
        endpoint = CATALOG_PATH
    except SeedError as exc:
        if "404" not in str(exc):
            raise
        # Dispatch-note shape (`GET /api/instruments?code=`); only on endpoint 404.
        endpoint = CATALOG_PATH_BY_CODE
        rows = []
        for code in codes:
            by_code = _rows_of(_get_json(session, f"{base_url}{CATALOG_PATH_BY_CODE}?code={code}", timeout))
            if not by_code:
                raise SeedError(f"eestock has no catalogue row for {code} ({endpoint})")
            rows.extend(by_code)

    by_symbol: Dict[str, Dict[str, Any]] = {}
    for row in rows:
        code = str(row.get("code") or "").strip()
        if code:
            by_symbol[code] = row

    missing = [code for code in codes if code not in by_symbol]
    if missing:
        raise SeedError(
            f"eestock catalogue ({endpoint}) has no row for {', '.join(missing)}; "
            "refusing to invent asset_class (06 row 5: asset_class 取 eestock type)"
        )
    return {code: by_symbol[code] for code in codes}, endpoint


def asset_class_of(row: Dict[str, Any], code: str) -> str:
    """Map the eestock `type` of one catalogue row to a QuantDinger asset class."""
    source_type = str(row.get("type") or "").strip().lower()
    if not source_type:
        raise SeedError(f"eestock row for {code} has no `type`; refusing to guess asset_class")
    mapped = EESTOCK_TYPE_TO_ASSET_CLASS.get(source_type)
    if not mapped:
        raise SeedError(
            f"eestock type {source_type!r} for {code} is outside the mapping "
            f"{sorted(EESTOCK_TYPE_TO_ASSET_CLASS)}; extend the table after re-evidence, do not guess"
        )
    return mapped


def exchange_of(code: str) -> str:
    for prefix, venue in _PREFIX_TO_EXCHANGE:
        if code.startswith(prefix):
            return venue
    raise SeedError(f"{code} has no CNETF venue prefix ({[p for p, _ in _PREFIX_TO_EXCHANGE]})")


# ---------------------------------------------------------------------------
# catalogue write (the ONLY approved path; idempotent upsert)
# ---------------------------------------------------------------------------

UPSERT_SQL = """
INSERT INTO qd_market_symbols (
    market, symbol, name, exchange, market_type, instrument_id,
    currency, settle_currency, asset_class, product_type, api_family,
    underlying_market, underlying_symbol, is_active, metadata_updated_at
) VALUES (
    %(market)s, %(symbol)s, %(name)s, %(exchange)s, 'spot', '',
    'CNY', 'CNY', %(asset_class)s, %(product_type)s, %(api_family)s,
    '', '', 1, NOW()
)
ON CONFLICT (market, symbol, exchange, market_type, instrument_id) DO UPDATE SET
    name = EXCLUDED.name,
    currency = EXCLUDED.currency,
    settle_currency = EXCLUDED.settle_currency,
    asset_class = EXCLUDED.asset_class,
    product_type = EXCLUDED.product_type,
    api_family = EXCLUDED.api_family,
    is_active = 1,
    metadata_updated_at = NOW()
"""


def product_taxonomy_of_market(market: str = MARKET) -> Tuple[str, str]:
    """`(product_type, api_family)` declared by the market module (registry = truth source).

    Debt ledger R117: this script must not write taxonomy literals.  A market with no
    declaration fails loudly (same posture as a missing eestock `type`).
    """
    backend_root = Path(__file__).resolve().parents[1]
    if str(backend_root) not in sys.path:
        sys.path.insert(0, str(backend_root))
    try:
        from app.markets.registry import declared_product_taxonomy_for_market
    except Exception as exc:  # pragma: no cover - import environment problem
        raise SeedError(f"cannot import app.markets.registry from {backend_root}: {exc}") from exc
    product_type, api_family = declared_product_taxonomy_for_market(market)
    if not product_type or not api_family:
        raise SeedError(
            f"market module {market!r} declares no (product_type, api_family); "
            "refusing to invent taxonomy (06 row 4: registry is the taxonomy truth source, R117)"
        )
    return product_type, api_family


def plan_rows(rows: Dict[str, Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Turn catalogue rows into `qd_market_symbols` parameters (source-derived fields)."""
    product_type, api_family = product_taxonomy_of_market()
    planned: List[Dict[str, Any]] = []
    for code, row in rows.items():
        if not _CODE_RE.match(code):
            raise SeedError(f"eestock code {code!r} is not a bare 6-digit CNETF code")
        planned.append(
            {
                "market": MARKET,
                "symbol": code,
                "name": str(row.get("name") or "")[:255],
                "exchange": exchange_of(code),
                "asset_class": asset_class_of(row, code),
                "product_type": product_type,
                "api_family": api_family,
            }
        )
    return planned


def write_rows(dsn: str, planned: List[Dict[str, Any]]) -> int:
    """Upsert the planned rows in ONE transaction; any failure rolls everything back."""
    import psycopg2

    try:
        conn = psycopg2.connect(dsn, connect_timeout=10)
    except psycopg2.Error as exc:
        raise SeedError(f"cannot connect to the target database ({_dsn_label(dsn)}): {exc}") from exc
    try:
        with conn:
            with conn.cursor() as cur:
                for params in planned:
                    cur.execute(UPSERT_SQL, params)
        return len(planned)
    except psycopg2.Error as exc:
        conn.rollback()
        raise SeedError(f"catalogue write failed on {_dsn_label(dsn)}, transaction rolled back: {exc}") from exc
    finally:
        conn.close()


def _dsn_label(dsn: str) -> str:
    """Human-readable, credential-free DSN label (host/db only) for logs and errors."""
    parsed = urlparse(dsn)
    host = f"{parsed.hostname}:{parsed.port}" if parsed.hostname else "?"
    return f"{parsed.scheme}://{unquote(parsed.username or '')}:***@{host}{parsed.path}"


def _dsn_dbname(dsn: str) -> str:
    return (urlparse(dsn).path or "").lstrip("/")


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Seed CNETF symbols from the eestock catalogue into qd_market_symbols")
    parser.add_argument("--codes", nargs="+", default=["159776"], help="6-digit codes to seed (default: 159776)")
    parser.add_argument("--base-url", default=os.getenv(_DEFAULT_BASE_URL_ENV, ""), help=f"eestock base URL (default: ${_DEFAULT_BASE_URL_ENV})")
    parser.add_argument("--database-url", default=os.getenv("DATABASE_URL", ""), help="target database DSN (default: $DATABASE_URL)")
    parser.add_argument("--timeout", type=float, default=float(os.getenv(_DEFAULT_TIMEOUT_ENV, _DEFAULT_TIMEOUT_SECS)), help=f"HTTP timeout seconds (default: ${_DEFAULT_TIMEOUT_ENV})")
    args = parser.parse_args(argv)

    codes: List[str] = [str(code).strip() for code in args.codes]
    for code in codes:
        if not _CODE_RE.match(code):
            print(f"sync_cnetf_symbols: REJECT code {code!r}: not a bare 6-digit code", file=sys.stderr)
            return 2
    if not args.base_url:
        print(f"sync_cnetf_symbols: REJECT --base-url/${_DEFAULT_BASE_URL_ENV} is empty (no default endpoint is invented)", file=sys.stderr)
        return 2
    if not args.database_url:
        print("sync_cnetf_symbols: REJECT --database-url/$DATABASE_URL is empty (refusing to guess a database)", file=sys.stderr)
        return 2

    base_url = args.base_url.rstrip("/")
    session = requests.Session()
    session.headers["Accept"] = "application/json"
    try:
        rows, endpoint = fetch_catalog(session, base_url, codes, args.timeout)
        planned = plan_rows(rows)
        written = write_rows(args.database_url, planned)
    except SeedError as exc:
        print(f"sync_cnetf_symbols: FAILED {exc}", file=sys.stderr)
        return 1

    print(json.dumps({
        "endpoint": endpoint,
        "base_url": base_url,
        "database": _dsn_dbname(args.database_url),
        "market": MARKET,
        "written": written,
        "rows": [
            {
                "symbol": row["symbol"],
                "exchange": row["exchange"],
                "asset_class": row["asset_class"],
                "source_type": str(rows[row["symbol"]].get("type")),
                "is_active": 1,
            }
            for row in planned
        ],
    }, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
