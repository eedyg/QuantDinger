"""W5 红测（R116）：主数据同步**不得**改动/降级 CNETF 目录行（幂等护栏）。

契约 / 债账锚（逐字来源）:
  债账 R116（`02-quantdinger-deploy-contract.md:213`）原文:
    「第三处资产类推导 = `app/services/symbol_master_sync.py:981 _default_asset_class()`
     未列市场回落 `"equity"` ⇒ 若 CN 主数据同步覆盖 CNETF 行，会把 `etf` 静默降级为
     `equity`；另有 `app/services/symbol_name.py:32 _CACHEABLE_MARKETS` 未含 CNETF
     （名字缓存不覆盖）。今日不可达（目录走专用脚本）。处置 = 债账：W5 加红测钉
     "主数据同步不得改动 CNETF 目录行"（幂等护栏），不空修。」
  audit-w4 §②-2（同一处判据 + 「W5 加红测钉住"主数据同步不得改动 CNETF 目录行"（幂等护栏），不空修」）
  契约 06 行5：「标的入库只允许走脚本/服务（禁路由内联写库）」= CNETF 目录的**写所有权**
  契约 06 行4：`MarketModule(key="CNETF", asset_class="etf")` = 资产类真源
  父层 W5 裁决 4：护栏**两道都做，各自有红测** —— ① 写路径对 CNETF 行「跳过 + 计数/日志」
    （日志必须带市场名与跳过原因）；② `_default_asset_class('CNETF')` 改注册表推导（不得落
    `equity`）；红测两条：① 同步遇 CNETF 行 ⇒ 目录行三元组不变 + 跳过计数 > 0；
    ② 同步遇 CNStock 行 ⇒ 行为逐字不变（防把护栏写宽）
  判例 R104（需 DB 的用例只连独立测试库 `qd_test_w1`，跑完 DROP）、R106（红测先行）

实测现状（W5 取证）:
    `_default_asset_class('CNETF')` = **'equity'**（字典未列 ⇒ `.get(market, "equity")`）
    `upsert_symbol_master([CNETF 行])` ⇒ `ON CONFLICT DO UPDATE SET asset_class = EXCLUDED.asset_class`
      ⇒ 我们把 159776 写成 `etf` 的那一行会被**静默**改成 `equity`
    `_CACHEABLE_MARKETS` 七个市场，无 CNETF ⇒ CNETF 的名字观测/别名全部被丢弃

判据（不新增契约外的要求）:
  T1 `test_master_sync_must_not_downgrade_cnetf_asset_class`（派工单点名用例名，逐字）
     —— 先零 DB 断言 `_default_asset_class('CNETF') != 'equity'` 且 = 注册表登记值（禁让
     DSN skip 掩盖红相）；再在 `qd_test_w1` 里插 CNETF 目录行，喂进主数据同步 ⇒
     目录行三元组 + 名字 + is_active **逐字不变**、行数 = 1（幂等）、跳过计数 > 0。
  T2 `_default_asset_class` 显式期望表（老市场逐字不变；铁律 4）。
  T3 写路径护栏 = 分区 + 计数 + 日志（日志带市场名与原因 = 可观测性要求）。
  T4 `sync_symbol_master(markets=['CNETF'])` ⇒ 显式「unsupported market」、rows=0、零库写。
  T5 CNStock 行行为逐字不变（防把护栏写宽）。
  T6 `_CACHEABLE_MARKETS` 含 CNETF 且与 `watchlist.VALID_MARKETS` 相等（钉住"镜像"纪律，
     防第八次漂移）；未注册市场探针必须仍被拒。
  T7 `persist_seed_name('CNETF', …)` 在 CNETF 资产行上真落观测/别名（DSN）。

运行:
  零 DB 面: bash w5/raw/run_unit.sh tests/unit/catalog/test_cnetf_master_sync_guard.py
  带 T1/T5/T7: bash w5/raw/run_unit.sh --db 同路径
"""

from __future__ import annotations

import os
import sys

_UNIT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _UNIT_DIR not in sys.path:
    sys.path.insert(0, _UNIT_DIR)

import pytest  # noqa: E402

CONTRACT_R116 = "债账 R116（02-quantdinger-deploy-contract.md:213）/ audit-w4 §②-2 / 父层 W5 裁决 4"
MARKET = "CNETF"
SYMBOL = "159776"
LEGACY_MARKETS = ("Crypto", "USStock", "CNStock", "HKStock", "Forex", "Futures", "MOEX")
PROBE_UNREGISTERED_MARKET = "QuantumX"


def _registry_asset_class(market: str) -> str:
    from app.markets.registry import MARKET_MODULES

    return str(getattr(MARKET_MODULES.get(market), "asset_class", "") or "").strip().lower()


# --------------------------------------------------------------------------- #
# T1 派工单点名用例（逐字名）
# --------------------------------------------------------------------------- #


def test_master_sync_must_not_downgrade_cnetf_asset_class(request, monkeypatch: pytest.MonkeyPatch) -> None:
    """主数据同步对 CNETF 目录行必须幂等/跳过；`_default_asset_class('CNETF')` 不得返回 `equity`。"""
    from app.services.symbol_master_sync import _default_asset_class, partition_catalogue_owned_rows

    # ① 零 DB 断言先行（R106：禁让 DSN skip 掩盖红相）
    got_default = _default_asset_class(MARKET)
    assert got_default != "equity", (
        f"{CONTRACT_R116}\n  -> `_default_asset_class('CNETF')` 返回 {got_default!r}："
        f"字典未列市场回落 'equity' ⇒ 任何主数据同步覆盖 CNETF 行都会把 `etf` **静默降级**为 `equity`"
        f"（资产类决定前端小数位/交易时段/规则，降级=用户可见的静默谎言）"
    )
    assert got_default == _registry_asset_class(MARKET), (
        f"{CONTRACT_R116}\n  -> 资产类必须从**注册表**推导（契约 06 行4 市场模块声明 = 真源），"
        f"实得 {got_default!r} vs 注册表 {_registry_asset_class(MARKET)!r}；"
        f"派工单：「从目录行/注册表取，禁硬编码字面量绕过真源」"
    )

    kept, skipped = partition_catalogue_owned_rows([
        _master_row(MARKET, SYMBOL),
        _master_row("CNStock", "600519"),
    ])
    assert [row.market for row in skipped] == [MARKET], (
        f"{CONTRACT_R116}\n  -> 写路径必须把 CNETF 行分区出来（契约 06 行5 目录写所有权 = 专用脚本）；"
        f"实得 skipped={[row.market for row in skipped]} kept={[row.market for row in kept]}"
    )
    assert [row.market for row in kept] == ["CNStock"], (
        f"{CONTRACT_R116}\n  -> 护栏不得写宽：CNStock 行必须照旧进写路径；实得 kept={[row.market for row in kept]}"
    )

    # ② 真库面（R104：`qd_test_w1`）
    from w2_contract import open_test_database

    db = open_test_database(request)
    _insert_cnetf_catalog_row(db)
    before = _catalog_snapshot(db)
    assert len(before) == 1, f"目录基线必须恰 1 行 CNETF，实得 {before!r}"

    from app.services.symbol_master_sync import upsert_symbol_master

    # 同步方形状最坏的喂法：自带 crypto/spot 分类 + 空 asset_class（走默认推导）+ 改名
    written = upsert_symbol_master([
        _master_row(
            MARKET, SYMBOL, name="被同步方改掉的名字", currency="USD",
            asset_class="", product_type="crypto", api_family="spot",
        )
    ])

    after = _catalog_snapshot(db)
    assert written == 0, (
        f"{CONTRACT_R116}\n  -> `upsert_symbol_master` 对 CNETF 行必须**不写**（跳过计数即返回值），"
        f"实得写入 {written} 行（契约 06 行5：CNETF 目录的写入者 = `scripts/sync_cnetf_symbols.py`）"
    )
    assert after == before, (
        f"{CONTRACT_R116}\n  -> 主数据同步改动了 CNETF 目录行（R116 的静默降级形态）：\n"
        f"     before={before}\n     after ={after}"
    )
    assert len(after) == 1, (
        f"{CONTRACT_R116}\n  -> 幂等：CNETF 目录行数必须恒 = 1（禁重复插行），实得 {len(after)}"
    )
    assert [row["asset_class"] for row in after] == [_registry_asset_class(MARKET)], (
        f"{CONTRACT_R116}\n  -> CNETF 目录行的 asset_class 必须恒 = 注册表登记值 "
        f"{_registry_asset_class(MARKET)!r}，实得 {[row['asset_class'] for row in after]}"
    )


# --------------------------------------------------------------------------- #
# T2 `_default_asset_class` 显式期望表（铁律 4：老市场逐字不变）
# --------------------------------------------------------------------------- #

#: 逐字期望（依据 = 现实现 `{"Crypto":"crypto","Forex":"forex","Futures":"futures"}.get(m,"equity")`
#: 与生产库实测分布 `w5/step1-db-before.log`；CNETF 行 = 注册表登记值，且必须 ≠ 'equity'）。
DEFAULT_ASSET_CLASS_EXPECTATIONS = {
    "Crypto": "crypto",
    "Forex": "forex",
    "Futures": "futures",
    "CNStock": "equity",
    "HKStock": "equity",
    "USStock": "equity",
    "MOEX": "equity",
    PROBE_UNREGISTERED_MARKET: "equity",   # 未知市场必须保持 'equity'（禁把注册表兜底漏进未知市场）
    "": "equity",                          # 空市场同上
}


@pytest.mark.parametrize(("market", "expected"), sorted(DEFAULT_ASSET_CLASS_EXPECTATIONS.items()))
def test_default_asset_class_legacy_markets_byte_identical(market: str, expected: str) -> None:
    """铁律 4：`_default_asset_class` 对老市场/未知市场的答案必须逐字不变。"""
    from app.services.symbol_master_sync import _default_asset_class

    got = _default_asset_class(market)
    assert got == expected, (
        f"{CONTRACT_R116}\n  -> `_default_asset_class({market!r})` 被改动：期望逐字 {expected!r}，实得 {got!r}"
        f"（派工单：老市场默认分支一字不改；注册表兜底只允许覆盖已登记市场，未知市场必须仍落 'equity'）"
    )


def test_default_asset_class_cnetf_follows_registry() -> None:
    """CNETF 的资产类必须来自注册表（禁在同步模块里写字面量）。"""
    from app.services.symbol_master_sync import _default_asset_class

    expected = _registry_asset_class(MARKET)
    assert expected, f"注册表必须登记 CNETF 的 asset_class（契约 06 行4）"
    got = _default_asset_class(MARKET)
    assert got == expected and got != "equity", (
        f"{CONTRACT_R116}\n  -> `_default_asset_class('CNETF')` 必须 = 注册表登记值 {expected!r}"
        f"且不得为 'equity'；实得 {got!r}"
    )


# --------------------------------------------------------------------------- #
# T3 写路径护栏 = 分区 + 计数 + 日志（可观测性）
# --------------------------------------------------------------------------- #


def test_upsert_logs_skipped_cnetf_rows(
    caplog: pytest.LogCaptureFixture, monkeypatch: pytest.MonkeyPatch
) -> None:
    """跳过必须可观测：日志带市场名与跳过原因（父层裁决 4「日志必须带市场名与跳过原因」）。"""
    import logging

    from app.services import symbol_master_sync

    def _boom(*_args, **_kwargs):
        raise AssertionError("R104: 全 CNETF 批次不得开库连接（跳过 = 零写）")

    monkeypatch.setattr(symbol_master_sync, "get_db_connection", _boom)

    upsert_symbol_master = symbol_master_sync.upsert_symbol_master

    with caplog.at_level(logging.INFO, logger="app.services.symbol_master_sync"):
        written = upsert_symbol_master([_master_row(MARKET, SYMBOL)])

    assert written == 0, f"{CONTRACT_R116}\n  -> 全 CNETF 批次的写入计数必须 = 0，实得 {written}"
    lines = [record.getMessage() for record in caplog.records]
    joined = " | ".join(lines)
    assert MARKET in joined, (
        f"{CONTRACT_R116}\n  -> 跳过日志必须带市场名 {MARKET!r}（可观测性），实得日志: {lines!r}"
    )
    assert any(token in joined.lower() for token in ("catalogue", "catalog", "所有权", "owned", "skip")), (
        f"{CONTRACT_R116}\n  -> 跳过日志必须带跳过原因（目录写所有权 / skip），实得: {lines!r}"
    )


def test_partition_keeps_snapshot_retirement_for_untouched_batches(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """T3b 护栏不得弄巧成拙：不含 CNETF 行的老市场快照必须照旧触发作用域退役 + 写入。

    实现约束（W5 车道实跑发现、已修）：`partition_catalogue_owned_rows` 返回普通 list，
    若无条件用它替换入参，`_retire_equity_snapshot` 的 `isinstance(rows, EquitySymbolSnapshot)`
    判据就永不为真 ⇒ HKStock/USStock 目录退役静默失效（= 把护栏写宽弄坏老市场）。仓内既有
    钉子 `tests/test_equity_catalog_reconciliation.py` 在同一次批次跑里也抓到了这条。
    """
    from app.services import symbol_master_sync

    recorded: list = []

    class _Cursor:
        def execute(self, sql, params=None) -> None:
            recorded.append((str(sql).strip().splitlines()[0], tuple(params or ())))

        def fetchone(self) -> dict:
            return {"total": 0}

        def fetchall(self) -> list:
            return []

        def close(self) -> None:
            return None

    class _Conn:
        def __enter__(self) -> "_Conn":
            return self

        def __exit__(self, *_exc) -> bool:
            return False

        def cursor(self) -> _Cursor:
            return _Cursor()

        def commit(self) -> None:
            return None

        def close(self) -> None:
            return None

    monkeypatch.setattr(symbol_master_sync, "get_db_connection", lambda *a, **k: _Conn())

    snapshot = symbol_master_sync.EquitySymbolSnapshot(
        [symbol_master_sync.SymbolMasterRow("HKStock", "00700", "Tencent", exchange="HKEX")],
        "HKStock",
        ["HKEX"],
    )
    written = symbol_master_sync.upsert_symbol_master(snapshot)

    statements = [sql for sql, _params in recorded]
    retire = [sql for sql in statements if sql.startswith("UPDATE qd_market_symbols SET is_active = 0")]
    assert written == 1, f"不含 CNETF 的老市场快照必须照旧写入，实得 {written}"
    assert retire, (
        f"{CONTRACT_R116}\n  -> 护栏把老市场快照的目录退役弄没了（isinstance 判据失效）："
        f"实得语句首行 {statements!r}"
    )

    # 混合批次：CNETF 行被跳过，CNStock 行照旧写入（且不多插一行）
    recorded.clear()
    written = symbol_master_sync.upsert_symbol_master([
        _master_row(MARKET, SYMBOL),
        _master_row("CNStock", "600519", name="贵州茅台"),
    ])
    inserts = [params for sql, params in recorded if sql.startswith("INSERT INTO qd_market_symbols")]
    markets_written = [params[0] for params in inserts]
    assert written == 1, f"混合批次只允许写 1 行（CNStock），实得 {written}"
    assert markets_written == ["CNStock"], (
        f"{CONTRACT_R116}\n  -> 写路径必须只跳过 CNETF 行：实得写入市场 {markets_written}"
    )


def test_sync_symbol_master_refuses_cnetf_market(monkeypatch: pytest.MonkeyPatch) -> None:
    """T4：`sync_symbol_master(markets=['CNETF'])` 必须显式拒绝且不碰库。"""
    from app.services import symbol_master_sync

    def _boom(*_args, **_kwargs):
        raise AssertionError("R104: 未注册市场不得开库连接（必须落在 unsupported market 分支）")

    monkeypatch.setattr(symbol_master_sync, "get_db_connection", _boom)

    stats = symbol_master_sync.sync_symbol_master(markets=[MARKET])
    entry = stats.get(MARKET) or {}
    assert entry.get("ok") is False, (
        f"{CONTRACT_R116}\n  -> CNETF 不在主数据同步的 fetcher 集内 ⇒ 必须显式 ok=False，实得 {entry!r}"
    )
    assert entry.get("rows") == 0, f"CNETF 同步必须 rows=0，实得 {entry!r}"
    assert "unsupported" in str(entry.get("error", "")).lower(), (
        f"必须给出显式 unsupported 原因（禁静默空统计），实得 {entry!r}"
    )


# --------------------------------------------------------------------------- #
# T5 CNStock 行行为逐字不变（父层裁决 4 红测 ②：防护栏写宽）
# --------------------------------------------------------------------------- #


def test_master_sync_cnstock_row_behaviour_unchanged(request, monkeypatch: pytest.MonkeyPatch) -> None:
    """老市场（CNStock）经同一写路径的落库结果必须逐字 = 今日答案（equity/crypto/spot/is_active=1）。"""
    from w2_contract import open_test_database

    db = open_test_database(request)
    _point_app_db_at_test_db(monkeypatch, request, db)

    from app.services.symbol_master_sync import upsert_symbol_master

    written = upsert_symbol_master([
        _master_row("CNStock", "600519", name="贵州茅台", currency="CNY", asset_class="")
    ])
    assert written == 1, (
        f"{CONTRACT_R116}\n  -> CNStock 行必须照旧写入（护栏写宽 = 破坏老市场行为）；实得 {written}"
    )

    rows = db.query(
        "SELECT asset_class, product_type, api_family, is_active, name, currency"
        " FROM qd_market_symbols WHERE market = 'CNStock' AND UPPER(symbol) = '600519'"
    )
    assert len(rows) == 1, f"CNStock 目录行数必须 = 1，实得 {rows!r}"
    asset_class, product_type, api_family, is_active, name, currency = rows[0]
    assert (str(asset_class), str(product_type), str(api_family), int(is_active)) == (
        "equity", "crypto", "spot", 1
    ), (
        f"{CONTRACT_R116}\n  -> CNStock 行的 taxonomy 必须逐字不变（今日实测全目录 CNStock = "
        f"`crypto|spot|crypto`，默认推导 = 'equity'）；实得 "
        f"{(str(asset_class), str(product_type), str(api_family), int(is_active))}"
    )
    assert str(name) == "贵州茅台" and str(currency) == "CNY", (
        f"CNStock 行的 name/currency 必须照旧写入，实得 {name!r}/{currency!r}"
    )


# --------------------------------------------------------------------------- #
# T6/T7 名字缓存白名单（R116 第二处）
# --------------------------------------------------------------------------- #


def test_symbol_name_cacheable_markets_include_cnetf() -> None:
    """`_CACHEABLE_MARKETS` 必须含 CNETF，且与 `watchlist.VALID_MARKETS` 相等（镜像纪律）。"""
    from app.services.market.watchlist import VALID_MARKETS
    from app.services.symbol_name import _CACHEABLE_MARKETS

    assert MARKET in _CACHEABLE_MARKETS, (
        f"{CONTRACT_R116}\n  -> `_CACHEABLE_MARKETS`（`app/services/symbol_name.py:32`）未登记 CNETF"
        f" ⇒ CNETF 的名字观测、`qd_market_assets.name` 回填、别名写入全被静默丢弃；实得 {sorted(_CACHEABLE_MARKETS)}"
    )
    for market in LEGACY_MARKETS:
        assert market in _CACHEABLE_MARKETS, f"老市场 {market} 必须仍在名字缓存白名单（一字不改）"
    assert PROBE_UNREGISTERED_MARKET not in _CACHEABLE_MARKETS, (
        f"未注册市场 {PROBE_UNREGISTERED_MARKET!r} 必须仍被名字缓存拒绝（禁把白名单写宽）"
    )
    assert _CACHEABLE_MARKETS == VALID_MARKETS, (
        f"名字缓存白名单的头注声明「Mirrors VALID_MARKETS」⇒ 两处必须相等（防第八处漂移）："
        f"_CACHEABLE_MARKETS={sorted(_CACHEABLE_MARKETS)} vs VALID_MARKETS={sorted(VALID_MARKETS)}"
    )


def test_persist_seed_name_accepts_cnetf(request, monkeypatch: pytest.MonkeyPatch) -> None:
    """T7（DSN）：CNETF 名字观测必须真落 `qd_asset_name_observations` + 别名。"""
    from w2_contract import open_test_database

    db = open_test_database(request)
    _ensure_observations_table(db)
    _insert_cnetf_catalog_row(db)  # 触发器生成 asset 行
    _point_app_db_at_test_db(monkeypatch, request, db)

    from app.services.symbol_name import persist_seed_name

    persist_seed_name(MARKET, SYMBOL, "银河创新成长ETF")

    observations = db.query(
        "SELECT o.name FROM qd_asset_name_observations o JOIN qd_market_assets a ON a.id = o.asset_id"
        " WHERE a.market = %s AND UPPER(a.symbol) = %s",
        (MARKET, SYMBOL),
    )
    assert observations, (
        f"{CONTRACT_R116}\n  -> CNETF 名字观测零落库（= 白名单未登记 CNETF 的可见后果）；实得 {observations!r}"
    )
    aliases = db.query(
        "SELECT alias FROM qd_market_symbol_aliases WHERE market = %s AND UPPER(symbol) = %s",
        (MARKET, SYMBOL),
    )
    assert aliases, f"CNETF 别名必须写入（搜索按名字命中依赖它），实得 {aliases!r}"


# --------------------------------------------------------------------------- #
# helpers
# --------------------------------------------------------------------------- #


def _master_row(market: str, symbol: str, **kwargs):
    from app.services.symbol_master_sync import SymbolMasterRow

    return SymbolMasterRow(market, symbol, kwargs.pop("name", f"row {symbol}"), **kwargs)


def _insert_cnetf_catalog_row(db) -> None:
    """按 W2 灌入脚本的写法插 CNETF 目录行（asset 行由触发器生成）。

    期望值真源 = 注册表（禁字面量）：asset_class 取市场模块声明，product_type/api_family
    取注册表声明（未声明时用 W2 脚本今日写的字面量 `cnetf`/`spot`，逐字复现生产行）。
    """
    from app.markets.registry import MARKET_MODULES

    module = MARKET_MODULES.get(MARKET)
    asset_class = str(getattr(module, "asset_class", "") or "etf")
    product_type = str(getattr(module, "product_type", "") or "cnetf")
    api_family = str(getattr(module, "api_family", "") or "spot")
    db.query(
        "INSERT INTO qd_market_symbols (market, symbol, name, exchange, currency, market_type,"
        " instrument_id, settle_currency, asset_class, product_type, api_family, is_active)"
        " VALUES (%s, %s, %s, '', 'CNY', 'spot', '', 'CNY', %s, %s, %s, 1)",
        (MARKET, SYMBOL, f"银河创新成长ETF", asset_class, product_type, api_family),
    )


def _ensure_observations_table(db) -> None:
    """Create `qd_asset_name_observations` **in the R104 test DB** from the shipped DDL.

    The W2 harness builds `qd_test_w1` from `migrations/init.sql`; the name-observation
    table ships in a later migration (`20261205_market_data_governance.sql`). The DDL is
    read from that migration file (no copy-paste schema drift) and runs only against
    `qd_test_w1` — production DDL is out of scope for this wave (零 DDL).
    """
    from pathlib import Path

    migration = Path(__file__).resolve().parents[3] / "migrations" / "20261205_market_data_governance.sql"
    if not migration.is_file():
        pytest.skip("未运行: 缺 migrations/20261205_market_data_governance.sql（无法为测试库建观测表）")
    text = migration.read_text(encoding="utf-8")
    marker = "CREATE TABLE IF NOT EXISTS qd_asset_name_observations"
    start = text.find(marker)
    if start < 0:
        pytest.skip("未运行: 迁移文件里找不到 qd_asset_name_observations 的 DDL")
    end = text.find(");", start)
    assert end > start, "qd_asset_name_observations 的 DDL 不完整"
    db.query(text[start:end + 2])


def _catalog_snapshot(db) -> list:
    rows = db.query(
        "SELECT symbol, name, asset_class, product_type, api_family, is_active, currency"
        " FROM qd_market_symbols WHERE market = %s AND UPPER(symbol) = %s"
        " ORDER BY exchange, symbol, instrument_id",
        (MARKET, SYMBOL),
    )
    keys = ("symbol", "name", "asset_class", "product_type", "api_family", "is_active", "currency")
    return [dict(zip(keys, tuple(row))) for row in rows]


def _point_app_db_at_test_db(monkeypatch: pytest.MonkeyPatch, request, db) -> None:
    """把 app 的 DB 层指向 R104 测试库（禁连生产库；跑完复位连接池）。"""
    from app.utils import db_postgres

    monkeypatch.setenv("DATABASE_URL", db.dsn)
    monkeypatch.setenv("QUANTDINGER_ENV_FILE", os.devnull)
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
