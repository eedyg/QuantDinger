"""W4 红测（R114）：market→`asset_class` 推导不得把 CNETF 兜底成 `crypto`。

契约 / 债账锚（逐字来源）:
  债账 R114（`02-quantdinger-deploy-contract.md:210`）
    «同一标的 `159776/CNETF` 在两个搜索面给出两种资产类 —— `symbols/search` 返
     `asset_class='crypto', product_type='crypto', api_family='spot'`，`assets/search`
     与 DB 行返 `asset_class='etf'`。根因 = 推导默认值兜底：
     `app/services/market/symbol_search.py:47`、`app/services/market/instrument_products.py:18`
     （默认 `"crypto"`）。…处置 = 债账 → W4 与 R112 一并修，且必须先枚举全部
     market→asset_class 推导点（带 grep 收据），禁止只补一处。»
  audit-w3 ②-2（同一处判据）+ 契约 06 行5「写入行必须带正确 `asset_class`（取自 eestock `type`）」
  契约 06 行4（`MarketModule(key="CNETF", asset_class="etf", ...)` = 市场模块的资产类真源）
  判例 R106（红测先写、先跑红；禁弱化）、判例 R104（需 DB 的用例只连独立测试库 `qd_test_w1`）

实测现状（W3-verify 真登录会话，原样证据 = `w3/raw/catalog_symbols_search_final.json`）:
    symbols/search?market=CNETF&keyword=159776
      -> {'market':'CNETF','symbol':'159776','asset_class':'crypto',
          'product_type':'crypto','api_family':'spot'}          # ← 缺陷
    assets/search?market=CNETF&keyword=159776
      -> asset_class='etf'                                       # ← 与 DB 行一致

判据（不新增契约外的要求）:
  T1 `test_symbols_search_reports_etf_not_crypto`（派工单点名用例名，逐字）
     —— 目录行形状（`{market,symbol,name}`，逐字来自 `app/data/market_symbols_seed.py:114`
     的返回形状）过 `dedupe_symbol_results`（搜索/热榜/精确查找的**唯一收敛点**）后，
     `asset_class` 必须 = 市场模块登记的资产类（**从 registry 推导，测试内禁字面量 `'etf'`**）
     且必须 `!= 'crypto'`。零 DB（`get_db_connection` 被替换成必抛桩 ⇒ 顺带证明
     本用例不连任何库，R104）。
  T2 反硬编码探针：目录行自带的 `asset_class` 必须**压过**任何市场级推导值（把行值换成
     探针值 `stock`/`bond`，输出必须跟着变 ⇒ 钉死「实现没有写死 `'etf'`」）。
  T3 老市场一字不改：7 个既有市场（`VALID_MARKETS` 全集）在无行、无库时兜底必须仍是
     `'crypto'`（R114 派工单「其它 market 的默认行为一字不改」）。
  T4 `instrument_products.py:18` 的第二处兜底：profile 默认资产类必须按 market 推导
     （CNETF ⇒ registry 值；不给 market ⇒ 老行为 `'crypto'`）。
  T5（DSN 门禁）两边必须一致：同一个 `qd_test_w1` 目录行，`symbols/search` 与
     `assets/search` 的 `asset_class` 必须逐字相等；探针行（行值 `bond`）两边都必须报 `bond`。

运行:
  零 DB 面: sudo -n docker run --rm -v "$PWD/backend_api_python:/repo" -w /repo \\
              quantdinger-backend-dev:local python -m pytest \\
              tests/unit/market/test_cnetf_asset_class_search.py -q -p no:cacheprovider --no-header
  带 T5:   加 --network quantdinger_quantdinger-network 与
              env QD_TEST_POSTGRES_DSN=postgresql://quantdinger:<pw>@postgres:5432/postgres
  （R104：T5 自建自删 `qd_test_w1`，禁连生产库 `quantdinger`）
"""

from __future__ import annotations

import os
import sys

_UNIT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _UNIT_DIR not in sys.path:
    sys.path.insert(0, _UNIT_DIR)

import pytest  # noqa: E402

CONTRACT_R114 = "债账 R114（02-quantdinger-deploy-contract.md:210）/ audit-w3 ②-2"
MARKET = "CNETF"
SYMBOL = "159776"
LEGACY_MARKETS = ("Crypto", "USStock", "CNStock", "HKStock", "Forex", "Futures", "MOEX")


def _registry_asset_class(market: str) -> str:
    """期望值真源 = 市场模块登记（契约 06 行4）。测试内不出现 `'etf'` 字面量。"""
    from app.markets.registry import MARKET_MODULES

    return str(MARKET_MODULES[market].asset_class)


def _dedupe(items, limit: int = 20) -> list:
    from app.services.market.symbol_search import dedupe_symbol_results

    return dedupe_symbol_results(items, limit)


def _block_db(monkeypatch: pytest.MonkeyPatch) -> None:
    """零 DB 桩：任何库访问立即抛错（R104 + 证明 CNETF 推导不依赖库）。"""
    from app.services.market import symbol_search

    def _boom(*_args, **_kwargs):
        raise AssertionError("R104: 本用例禁连任何数据库（生产库 quantdinger 尤禁）")

    monkeypatch.setattr(symbol_search, "get_db_connection", _boom)


def _fake_catalog(monkeypatch: pytest.MonkeyPatch, rows_by_symbol: dict) -> None:
    """把目录查询替成内存目录（行值可注入探针 ⇒ 反硬编码）。"""
    from app.services.market import symbol_search

    class _Cursor:
        def __init__(self) -> None:
            self._rows: list = []

        def execute(self, query: str, args=None) -> None:
            args = tuple(args or ())
            market = args[0] if args else ""
            wanted = [str(s).upper() for s in args[1:] if isinstance(s, str) and str(s).strip()]
            self._rows = [
                {"market": market, "symbol": sym, "asset_class": rows_by_symbol[sym]}
                for sym in wanted
                if sym in rows_by_symbol
            ]

        def fetchall(self) -> list:
            return list(self._rows)

        def close(self) -> None:
            return None

    class _Conn:
        def cursor(self) -> _Cursor:
            return _Cursor()

        def close(self) -> None:
            return None

        def commit(self) -> None:
            return None

    class _Ctx:
        def __enter__(self) -> _Conn:
            return _Conn()

        def __exit__(self, *_exc) -> bool:
            return False

    monkeypatch.setattr(symbol_search, "get_db_connection", lambda *a, **k: _Ctx())


def test_symbols_search_reports_etf_not_crypto(monkeypatch: pytest.MonkeyPatch) -> None:
    """派工单点名用例（逐字名）。CNETF 目录行经搜索收敛点后资产类必须是 etf 类真源。"""
    _block_db(monkeypatch)
    expected = _registry_asset_class(MARKET)

    rows = _dedupe([{"market": MARKET, "symbol": SYMBOL, "name": "招商国证生物医药指数ETF"}], 20)

    assert len(rows) == 1, f"{CONTRACT_R114}\n  -> 搜索收敛点必须保留 1 行，实得 {rows!r}"
    got = rows[0]["asset_class"]
    assert got != "crypto", (
        f"{CONTRACT_R114}\n  -> `symbols/search` 把 CNETF 报成加密货币就是本条债账的可见形态"
        f"（audit-w3 ②-2：前端按 crypto 规则取小数位/交易时段/规则）；实得 {got!r}"
    )
    assert got == expected, (
        f"{CONTRACT_R114}\n  -> asset_class 必须 = 市场模块登记的资产类 {expected!r}"
        f"（契约 06 行4 registry `asset_class`，测试内禁字面量），实得 {got!r}"
    )


@pytest.mark.parametrize("probe_value", ["stock", "bond"])
def test_catalog_row_asset_class_wins_over_fallback(
    monkeypatch: pytest.MonkeyPatch, probe_value: str
) -> None:
    """反硬编码探针：目录行（与 `assets/search` 同源）的资产类必须压过市场级兜底。"""
    _fake_catalog(monkeypatch, {SYMBOL: probe_value})

    rows = _dedupe([{"market": MARKET, "symbol": SYMBOL, "name": ""}], 20)

    assert len(rows) == 1, f"{CONTRACT_R114}\n  -> 实得 {rows!r}"
    got = rows[0]["asset_class"]
    assert got == probe_value, (
        f"{CONTRACT_R114}\n  -> 实现写死了资产类：目录行值是 {probe_value!r}，输出却是 {got!r}"
        f"（派工单「从 DB 行/真源取，禁硬编码字面量绕过真源」）"
    )


def test_legacy_markets_keep_crypto_fallback(monkeypatch: pytest.MonkeyPatch) -> None:
    """派工单「其它 market 的默认行为一字不改」：7 个既有市场的兜底必须恒为 `crypto`。"""
    _block_db(monkeypatch)

    for market in LEGACY_MARKETS:
        rows = _dedupe([{"market": market, "symbol": "159776", "name": ""}], 20)
        assert len(rows) == 1, f"{market}: 收敛点必须保留 1 行，实得 {rows!r}"
        assert rows[0]["asset_class"] == "crypto", (
            f"{CONTRACT_R114}\n  -> 老市场 {market} 的默认资产类被改动：实得 "
            f"{rows[0]['asset_class']!r}，派工单要求一字不改（'crypto'）"
        )


def test_instrument_profile_default_resolves_by_market() -> None:
    """第二处兜底（`instrument_products.py:18` 的 dataclass 默认）必须按 market 推导。"""
    from app.services.market.instrument_products import InstrumentProductProfile

    expected = _registry_asset_class(MARKET)

    cnetf = InstrumentProductProfile(market=MARKET).as_dict()
    assert cnetf["asset_class"] != "crypto", (
        f"{CONTRACT_R114}\n  -> `InstrumentProductProfile` 的默认资产类写死 crypto："
        f"market={MARKET} 时 as_dict() 实得 {cnetf['asset_class']!r}"
    )
    assert cnetf["asset_class"] == expected, (
        f"{CONTRACT_R114}\n  -> 必须 = registry 登记的 {expected!r}，实得 {cnetf['asset_class']!r}"
    )

    # 老行为：不给 market（crypto venue 的既有调用形状）⇒ 兜底恒 crypto，一字不改。
    assert InstrumentProductProfile().as_dict()["asset_class"] == "crypto", (
        f"{CONTRACT_R114}\n  -> 无 market 的 profile 默认必须保持 legacy 'crypto'"
        f"（crypto venue 面零行为变更）"
    )


def test_symbols_search_and_assets_search_agree(request, monkeypatch: pytest.MonkeyPatch) -> None:
    """R114 的验收判据本体：同一目录行在两个搜索面必须给出**同一个**资产类（R104 测试库）。"""
    from w2_contract import open_test_database

    db = open_test_database(request)  # 缺 DSN ⇒ 显式 skip（禁连生产库）

    _insert_symbol(db, SYMBOL, "etf")
    _insert_symbol(db, "510300", "bond")  # 反硬编码探针行

    _point_app_db_at_test_db(monkeypatch, request, db)

    from app.services.market.assets import search_market_assets
    from app.services.market.symbol_search import search_market_symbols

    for symbol in (SYMBOL, "510300"):
        symbols_face = search_market_symbols(market=MARKET, keyword=symbol, limit=10)
        assets_face = search_market_assets(market=MARKET, keyword=symbol, limit=10)
        assert symbols_face, f"symbols/search 对 {symbol} 零命中（目录行已插入，不该为空）"
        assert assets_face, f"assets/search 对 {symbol} 零命中（触发器应生成 asset 行）"
        got_symbols = symbols_face[0]["asset_class"]
        got_assets = str(assets_face[0]["asset_class"])
        assert got_symbols == got_assets, (
            f"{CONTRACT_R114}\n  -> 两个搜索面资产类不一致（R114 的缺陷形态）："
            f"symbols/search={got_symbols!r} vs assets/search={got_assets!r}（标的 {symbol}）"
        )
        assert got_symbols == _db_asset_class(db, symbol), (
            f"{CONTRACT_R114}\n  -> symbols/search 必须报目录行的资产类（真源）："
            f"DB={_db_asset_class(db, symbol)!r}，实得 {got_symbols!r}"
        )


# --------------------------------------------------------------------------- #
# T5 helpers（只在 DSN 门禁下执行；全部落在 qd_test_w1 内）
# --------------------------------------------------------------------------- #

def _insert_symbol(db, symbol: str, asset_class: str) -> None:
    db.query(
        "INSERT INTO qd_market_symbols (market, symbol, name, exchange, market_type,"
        " instrument_id, asset_class, product_type, api_family, is_active)"
        " VALUES (%s, %s, %s, '', 'spot', '', %s, %s, 'spot', 1)",
        (MARKET, symbol, f"probe {symbol}", asset_class, MARKET.lower()),
    )


def _db_asset_class(db, symbol: str) -> str:
    return str(db.symbol_rows(MARKET, symbol)[0]["asset_class"])


def _point_app_db_at_test_db(monkeypatch: pytest.MonkeyPatch, request, db) -> None:
    """把 app 的 DB 层指向 R104 测试库（禁连生产库；跑完复位连接池）。

    连接池是进程级单例（`app/utils/db_postgres._connection_pool`）⇒ 先置空，让本次
    调用按 `DATABASE_URL`（= `qd_test_w1`）重建；session finalizer 关池并置空，
    禁把指向测试库的池留给后续用例。
    """
    from app.utils import db_postgres

    monkeypatch.setenv("DATABASE_URL", db.dsn)
    monkeypatch.setenv("QUANTDINGER_ENV_FILE", os.devnull)  # 阻断部署 .env 覆盖
    monkeypatch.setattr(db_postgres, "_connection_pool", None)

    def _reset_pool() -> None:
        pool = getattr(db_postgres, "_connection_pool", None)
        if pool is not None:
            try:
                pool.closeall()
            except Exception:  # pragma: no cover - best-effort cleanup
                pass
        db_postgres._connection_pool = None

    request.session.addfinalizer(_reset_pool)
