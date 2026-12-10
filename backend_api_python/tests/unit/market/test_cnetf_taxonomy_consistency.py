"""W5 红测（R117）：同一标的在两个搜索面的**产品分类三元组**必须一致，且 CNETF 不得落加密执行族。

契约 / 债账锚（逐字来源）:
  债账 R117（`02-quantdinger-deploy-contract.md:212`）原文:
    「`symbols/search` 对 CNETF 报 `product_type='crypto'`、`api_family='spot'`，而
     `assets/search` 报 `product_type='cnetf'`。根因 = 默认值兜底：
     `app/services/market/symbol_search.py:70`（`product_type or "crypto"`）、`:71`
     （`api_family or market_type or "spot"`）。`api_family=spot` 属加密货币交易所取数/下单族
     ⇒ **禁止在启用交易面板/实盘门禁（ADR-038）打开之前保留此项**；W5 用红测钉"两个搜索面
     三元组 `(asset_class, product_type, api_family)` 必须一致"后修复。」
  audit-w4 §②-1（父层裁决）：「一旦未来启用交易面板或实盘门禁（ADR-038）打开，CNETF 会被
     路由到 crypto 执行面 ⇒ **必须先关**」
  父层 W5 裁决 1（值裁决）：`api_family = "stock"` —— 否 `eestock`（把数据源名塞进执行/取数族
     词表 = 类别混淆）、否 `cnetf`（与 product_type 同值 = 字段冗余）；取 `stock`：
     仓内既成 + 被四个消费点精确分流 + 有文档（`docs/trading/STRATEGY_DEV_GUIDE.md:179`
     = `equity / direct_equity / stock`）。**附带必做判据**：红测钉住 CNETF 的交易日历/时段
     = 中国交易所时段（证明该路由方向正确，不是巧合通过）。
  契约 06 行4（`MarketModule(key="CNETF", asset_class="etf", supports={"session": "exchange-hours"})`
     = 市场模块声明 = taxonomy 真源）；契约 06 行5（目录写入只允许走脚本/服务）
  判例 R106（红测先写、先跑红；契约正源 > 派工单）、R104（需 DB 的用例只连 `qd_test_w1`）、
  R113（HTTP/真渲染面必须真会话——本文件的 DSN 用例走服务层，不碰 HTTP）

实测现状（W5 步骤 1-E，真登录会话，`w5/raw/BEFORE_symbols_search.json` / `BEFORE_assets_search.json`）:
    symbols/search?market=CNETF&keyword=159776
      -> {'asset_class':'etf','product_type':'crypto','api_family':'spot'}   # ← R117 缺陷
    assets/search?market=CNETF&keyword=159776
      -> {'asset_class':'etf','product_type':'cnetf'}（asset 行不发布 api_family；
         api_family 在 asset 的 product 行 = 目录列，现值 'spot'）

判据（不新增契约外的要求）:
  T1 `test_both_search_surfaces_agree_on_cnetf_taxonomy`（派工单点名用例名，逐字；DSN 门禁）
     —— 同一目录行在 `search_market_symbols` 与 `search_market_assets` 两条服务车道上给出的
     三元组 `(asset_class, product_type, api_family)` **完全一致**，且 `api_family != 'spot'`、
     `product_type != 'crypto'`。
  T2 符号面零 DB 推导：目录不可达时 CNETF 三元组必须 = 注册表声明（证明不依赖库、不写死字面量）。
  T3 反硬编码探针：目录行自带的三列必须**压过**市场级兜底（探针值逐列注入，输出必须跟着变）。
  T4 老市场不变性表（父层裁决 5：扩到 product_type + api_family 两列）：
     `Crypto(spot/swap)/USStock/CNStock/HKStock/Forex/Futures/MOEX` 的三元组逐字期望 vs 实得；
     禁"取到值就算过"。
  T5 注册表声明本体：CNETF 声明 = (`etf`,`cnetf`,`stock`)（契约值在**测试内**逐字钉住，
     生产代码禁字面量）；7 个老市场必须不声明（= 逐字 legacy `crypto`/`spot`）。
  T6 父层裁决 1 附带判据：`api_family='stock'` ⇒ CNETF 的**交易日历/时段 = 中国交易所时段**
     （XSHG），与 CNStock 逐字同答；含日历、会话开/闭/午休/周末、CST 跨日的 bar 日期、
     日线收盘截止、未收盘 bar 过滤六项。
  T7 灌入脚本 = 目录写入口：脚本写入 DB 的三元组必须 = 注册表声明（脚本内禁字面量；
     反硬编码探针：eestock `type=stock` 的标的资产类必须跟着变）。
  T8 目录列与注册表一致性门禁（步骤 7 的 `qd-check-runtime.sh` 新增断言的 pytest 侧同判据）。

运行:
  零 DB 面: bash w5/raw/run_unit.sh tests/unit/market/test_cnetf_taxonomy_consistency.py
  带 T1/T3/T7/T8: bash w5/raw/run_unit.sh --db 同路径
  （R104：测试库 `qd_test_w1` 自建自删，禁连生产库 `quantdinger`）
"""

from __future__ import annotations

import calendar as _pycalendar
import datetime as _dt
import os
import sys
from pathlib import Path

_UNIT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _UNIT_DIR not in sys.path:
    sys.path.insert(0, _UNIT_DIR)

import pytest  # noqa: E402

CONTRACT_R117 = "债账 R117（02-quantdinger-deploy-contract.md:212）/ audit-w4 §②-1 / 父层 W5 裁决 1+2"
MARKET = "CNETF"
SYMBOL = "159776"

#: 七个先于 CNETF 存在的老市场（`watchlist.VALID_MARKETS` 全集去掉 CNETF）。
LEGACY_MARKETS = ("Crypto", "USStock", "CNStock", "HKStock", "Forex", "Futures", "MOEX")

#: 契约值（父层 W5 裁决 1）——**只允许出现在测试里**，生产代码必须从注册表推导。
CONTRACT_ASSET_CLASS = "etf"
CONTRACT_PRODUCT_TYPE = "cnetf"
CONTRACT_API_FAMILY = "stock"

#: 老市场今日逐字答案（步骤 1-D 生产库分布实测：`crypto|spot` 是全目录种子默认值）。
LEGACY_ASSET_CLASS = "crypto"
LEGACY_PRODUCT_TYPE = "crypto"
LEGACY_API_FAMILY = "spot"

# --------------------------------------------------------------------------- #
# 期望值真源（测试内不出现 CNETF 三列字面量；字面量只出现在 T5 的契约声明断言里）
# --------------------------------------------------------------------------- #


def _module(market: str):
    from app.markets.registry import MARKET_MODULES

    return MARKET_MODULES.get(market)


def _registry_asset_class(market: str) -> str:
    """asset_class 真源 = 市场模块登记（契约 06 行4）。"""
    return str(getattr(_module(market), "asset_class", "") or "").strip().lower()


def _registry_taxonomy(market: str) -> tuple[str, str]:
    """注册表声明的 `(product_type, api_family)`；未声明 = 空串（⇒ 走 legacy 兜底）。

    读取用 `getattr(..., "")`：W5 之前 `MarketModule` 没有这两列，本函数返回
    `("", "")`，于是 T1/T2 落在 legacy 兜底值上 ⇒ 红（这正是 R117 的缺陷形态）。
    """
    module = _module(market)
    return (
        str(getattr(module, "product_type", "") or "").strip().lower(),
        str(getattr(module, "api_family", "") or "").strip().lower(),
    )


def _registry_triplet(market: str) -> tuple[str, str, str]:
    """期望三元组 = (注册表 asset_class, 声明 product_type, 声明 api_family)。

    声明缺失时用 legacy 值占位，使 T1/T2 在红相给出可读断言差（而不是 ImportError）。
    """
    product_type, api_family = _registry_taxonomy(market)
    return (
        _registry_asset_class(market),
        product_type or LEGACY_PRODUCT_TYPE,
        api_family or LEGACY_API_FAMILY,
    )


def _triplet(row: dict) -> tuple[str, str, str]:
    return (
        str(row.get("asset_class") or "").strip().lower(),
        str(row.get("product_type") or "").strip().lower(),
        str(row.get("api_family") or "").strip().lower(),
    )


# --------------------------------------------------------------------------- #
# 零 DB 桩（R104 + 证明 CNETF 推导不依赖库）与内存目录桩（反硬编码）
# --------------------------------------------------------------------------- #


def _block_db(monkeypatch: pytest.MonkeyPatch) -> None:
    from app.services.market import symbol_search

    def _boom(*_args, **_kwargs):
        raise AssertionError("R104: 本用例禁连任何数据库（生产库 quantdinger 尤禁）")

    monkeypatch.setattr(symbol_search, "get_db_connection", _boom)


def _fake_catalog(monkeypatch: pytest.MonkeyPatch, probe: dict) -> None:
    """把目录查询替成内存目录（三列探针值可注入 ⇒ 反硬编码）。

    桩只回 `asset_class` 一列也能工作：实现必须对缺列容错（`.get()`），
    这一条同时钉住 W4 已有桩的形状兼容性。
    """
    from app.services.market import symbol_search

    columns = tuple(sorted(probe))

    class _Cursor:
        def __init__(self) -> None:
            self._rows: list = []

        def execute(self, query: str, args=None) -> None:
            args = tuple(args or ())
            market = args[0] if args else ""
            wanted = [str(s).upper() for s in args[1:] if isinstance(s, str) and str(s).strip()]
            self._rows = [
                {"market": market, "symbol": sym, **{col: probe[col] for col in columns}}
                for sym in wanted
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


def _dedupe(items, limit: int = 20) -> list:
    from app.services.market.symbol_search import dedupe_symbol_results

    return dedupe_symbol_results(items, limit)


def _cnetf_row_row_shape() -> dict:
    """目录搜索的行形状（逐字来自 `app/data/market_symbols_seed.py:114` = 仅三列）。"""
    return {"market": MARKET, "symbol": SYMBOL, "name": "招商国证生物医药指数ETF"}


# --------------------------------------------------------------------------- #
# T1 派工单点名用例（逐字名）
# --------------------------------------------------------------------------- #


def test_both_search_surfaces_agree_on_cnetf_taxonomy(request, monkeypatch: pytest.MonkeyPatch) -> None:
    """R117 的判据本体：同一目录行在两个搜索服务上的三元组必须逐字一致且非加密执行族。"""
    from w2_contract import open_test_database

    # 非 DB 断言先行（禁让 DSN skip 掩盖红相）：注册表必须已声明 CNETF 的 taxonomy。
    declared = _registry_taxonomy(MARKET)
    assert declared == (CONTRACT_PRODUCT_TYPE, CONTRACT_API_FAMILY), (
        f"{CONTRACT_R117}\n  -> 注册表必须声明 CNETF 的 (product_type, api_family) ="
        f" ({CONTRACT_PRODUCT_TYPE!r}, {CONTRACT_API_FAMILY!r})（父层 W5 裁决 1：`stock` 是仓内既成、"
        f"被消费点精确分流、有文档的股票族值；`api_family='spot'` 属加密货币取数/下单族，"
        f"在启用交易面（ADR-038）之前禁止保留）；实得 {declared!r}"
    )

    db = open_test_database(request)  # 缺 DSN ⇒ 显式 skip（禁连生产库）
    _insert_catalog_row(db, triplet=_registry_triplet(MARKET))
    _point_app_db_at_test_db(monkeypatch, request, db)

    from app.services.market.assets import get_asset_capabilities, search_market_assets
    from app.services.market.symbol_search import search_market_symbols

    symbols_face = search_market_symbols(market=MARKET, keyword=SYMBOL, limit=10)
    assert symbols_face, "symbols/search 对 159776 零命中（目录行已插入，不该为空）"
    assets_face = search_market_assets(market=MARKET, keyword=SYMBOL, limit=10)
    assert assets_face, "assets/search 对 159776 零命中（触发器应生成 asset 行）"

    asset_id = int(assets_face[0]["asset_id"])
    capabilities = get_asset_capabilities(asset_id)
    contexts = capabilities.get("contexts") or []
    assert contexts, f"assets/search 侧的 asset 无 product 行（api_family 无来源）：{capabilities!r}"

    symbols_triplet = _triplet(symbols_face[0])
    assets_triplet = (
        str(assets_face[0].get("asset_class") or "").strip().lower(),
        str(assets_face[0].get("product_type") or "").strip().lower(),
        str(contexts[0].get("api_family") or "").strip().lower(),
    )

    assert symbols_triplet == assets_triplet, (
        f"{CONTRACT_R117}\n  -> 同一标的 `159776/CNETF` 在两个搜索面给出两套产品分类："
        f"symbols/search={symbols_triplet} vs assets/search={assets_triplet}"
        f"（三元组 = (asset_class, product_type, api_family)）"
    )
    assert symbols_triplet[2] != "spot", (
        f"{CONTRACT_R117}\n  -> `api_family='spot'` 是加密货币交易所取数/下单族（R117 明令：禁止在"
        f"启用交易面板/实盘门禁 ADR-038 之前保留）；两侧实得 api_family={symbols_triplet[2]!r}"
    )
    assert symbols_triplet[1] != "crypto", (
        f"{CONTRACT_R117}\n  -> symbols/search 把 CNETF 报成 `product_type='crypto'` = 本条债账的可见"
        f"形态（前端按 crypto 规则取小数位/时段/规则）；实得 {symbols_triplet[1]!r}"
    )
    assert symbols_triplet == _registry_triplet(MARKET), (
        f"{CONTRACT_R117}\n  -> 两侧一致还不够：三元组必须等于注册表声明 "
        f"{_registry_triplet(MARKET)}（契约 06 行4 市场模块声明 = taxonomy 真源）；实得 {symbols_triplet}"
    )


# --------------------------------------------------------------------------- #
# T2 零 DB 推导（注册表 = 真源）
# --------------------------------------------------------------------------- #


def test_symbols_face_taxonomy_derives_from_registry_without_db(monkeypatch: pytest.MonkeyPatch) -> None:
    """目录不可达时，CNETF 三元组必须来自注册表声明（不依赖库、不写死字面量）。"""
    _block_db(monkeypatch)
    rows = _dedupe([_cnetf_row_row_shape()], 20)

    assert len(rows) == 1, f"搜索收敛点必须保留 1 行，实得 {rows!r}"
    got = _triplet(rows[0])
    assert got == _registry_triplet(MARKET), (
        f"{CONTRACT_R117}\n  -> 符号面的 taxonomy 必须 = 注册表声明 {_registry_triplet(MARKET)}"
        f"（asset_class 取市场模块、product_type/api_family 取市场模块声明；"
        f"现默认兜底 = {LEGACY_PRODUCT_TYPE!r}/{LEGACY_API_FAMILY!r} = 全目录种子的默认值，"
        f"不是 CNETF 的真实分类）；实得 {got}"
    )
    assert got[2] != "spot", f"{CONTRACT_R117}\n  -> api_family 不得为加密执行族 'spot'，实得 {got[2]!r}"


@pytest.mark.parametrize(
    "probe",
    [
        {"asset_class": "bond", "product_type": "tokenized_equity", "api_family": "reality"},
        {"asset_class": "stock", "product_type": "direct_equity", "api_family": "stock"},
    ],
)
def test_catalog_row_taxonomy_wins_over_market_fallback(
    monkeypatch: pytest.MonkeyPatch, probe: dict
) -> None:
    """T3 反硬编码：目录行自带的三列必须压过市场级兜底（写死常量必被打红）。"""
    _fake_catalog(monkeypatch, probe)

    rows = _dedupe([{"market": MARKET, "symbol": SYMBOL, "name": ""}], 20)

    assert len(rows) == 1, f"实得 {rows!r}"
    got = _triplet(rows[0])
    expected = (probe["asset_class"], probe["product_type"], probe["api_family"])
    assert got == expected, (
        f"{CONTRACT_R117}\n  -> 实现把 taxonomy 写死了：目录行 = {expected}，输出 = {got}"
        f"（派工单「按真源/注册表推导，禁硬编码字面量绕过真源」；R116 同源）"
    )


# --------------------------------------------------------------------------- #
# T4 老市场不变性表（父层裁决 5：asset_class + product_type + api_family 三列逐字）
# --------------------------------------------------------------------------- #

#: 逐字期望表（键 = (market, market_type)；值 = (asset_class, product_type, api_family)）。
#: 依据 = 步骤 1-D 生产库实测（老市场全部 `crypto|spot`）+ W4 已钉的 asset_class 兜底
#: （`LEGACY_ASSET_CLASS_MARKETS` ⇒ 'crypto'）+ crypto venue 分类器现状。
LEGACY_TAXONOMY_EXPECTATIONS = {
    ("Crypto", "spot"): ("crypto", "crypto", "spot"),
    ("Crypto", "swap"): ("crypto", "crypto", "swap"),
    ("USStock", ""): ("crypto", "crypto", "spot"),
    ("CNStock", ""): ("crypto", "crypto", "spot"),
    ("HKStock", ""): ("crypto", "crypto", "spot"),
    ("Forex", ""): ("crypto", "crypto", "spot"),
    ("Futures", ""): ("crypto", "crypto", "spot"),
    ("MOEX", ""): ("crypto", "crypto", "spot"),
}


@pytest.mark.parametrize(
    ("market", "market_type", "expected"),
    [
        (key[0], key[1], value)
        for key, value in sorted(LEGACY_TAXONOMY_EXPECTATIONS.items(), key=lambda item: str(item[0]))
    ],
)
def test_legacy_market_taxonomy_is_byte_identical(
    monkeypatch: pytest.MonkeyPatch, market: str, market_type: str, expected: tuple
) -> None:
    """铁律 4：老市场的 product_type/api_family/asset_class 推导在改动前后必须逐字不变。

    期望 = 显式字面量表（禁"取到值就算过"）；目录被桩封锁 ⇒ 断言的正是默认分支本身。
    """
    _block_db(monkeypatch)

    rows = _dedupe([{"market": market, "symbol": "600519", "name": "", "market_type": market_type}], 20)

    assert len(rows) == 1, f"{market}/{market_type}: 收敛点必须保留 1 行，实得 {rows!r}"
    got = _triplet(rows[0])
    assert got == expected, (
        f"{CONTRACT_R117}\n  -> 老市场 {market}（market_type={market_type!r}）的默认 taxonomy 被改动："
        f"期望逐字 {expected}，实得 {got}（派工单铁律 4：其它市场默认分支一字不改）"
    )


def test_cnetf_taxonomy_is_the_only_declared_market() -> None:
    """T5 注册表声明本体：CNETF 声明契约值；七个老市场必须不声明（= 逐字 legacy）。"""
    declared = _registry_taxonomy(MARKET)
    assert declared == (CONTRACT_PRODUCT_TYPE, CONTRACT_API_FAMILY), (
        f"{CONTRACT_R117}\n  -> CNETF 必须声明 ({CONTRACT_PRODUCT_TYPE!r}, {CONTRACT_API_FAMILY!r})"
        f"（父层 W5 裁决 1：取 `stock`；否 `eestock`=数据源名混进族词表、否 `cnetf`=与 product_type 冗余）；"
        f"实得 {declared!r}"
    )
    assert _registry_asset_class(MARKET) == CONTRACT_ASSET_CLASS, (
        f"{CONTRACT_R117}\n  -> CNETF 的 asset_class 必须 = {CONTRACT_ASSET_CLASS!r}"
        f"（契约 06 行4）；实得 {_registry_asset_class(MARKET)!r}"
    )
    for market in LEGACY_MARKETS:
        legacy = _registry_taxonomy(market)
        assert legacy == ("", ""), (
            f"{CONTRACT_R117}\n  -> 老市场 {market} 不得声明 taxonomy（声明=改变默认分支）："
            f"必须留空让 {LEGACY_PRODUCT_TYPE!r}/{LEGACY_API_FAMILY!r} 逐字存活（W4 的 "
            f"`LEGACY_ASSET_CLASS_MARKETS` 门 = 同一纪律）；实得 {legacy!r}"
        )


# --------------------------------------------------------------------------- #
# T6 父层裁决 1 附带判据：api_family='stock' ⇒ 中国交易所日历/时段
# --------------------------------------------------------------------------- #

_CN_TZ = _dt.timezone(_dt.timedelta(hours=8))


def _utc_epoch(*args: int) -> int:
    return _pycalendar.timegm(_dt.datetime(*args, tzinfo=_dt.timezone.utc).timetuple())


def test_api_family_stock_routes_cnetf_into_china_exchange_calendar() -> None:
    """父层 W5 裁决 1 的附带必做判据（逐字）：CNETF 的交易日历/时段 = 中国交易所时段。

    钉的是**路由方向正确**，不是巧合通过：日历码、会话开/闭/午休/周末、CST 跨日的 bar 日期、
    日线收盘截止、未收盘 bar 过滤六项全部与 CNStock 逐字同答。
    """
    from app.services import market_schedule as ms

    # 1) 日历码 = 上海（XSHG），与 CNStock 同源
    assert ms.CALENDAR_BY_MARKET.get(MARKET) == "XSHG", (
        f"父层 W5 裁决 1（`api_family='stock'` ⇒ 股票数据日历路径）\n  -> CNETF 必须登记进 "
        f"market_schedule.CALENDAR_BY_MARKET = 'XSHG'（中国交易所日历；registry 已声明 "
        f"supports.session='exchange-hours'）；实得 {ms.CALENDAR_BY_MARKET.get(MARKET)!r}"
    )
    assert ms.CALENDAR_BY_MARKET[MARKET] == ms.CALENDAR_BY_MARKET["CNStock"], (
        "CNETF 与 CNStock 必须同一张交易所日历（在岸 ETF 与 A 股同属 SSE/SZSE 时段）"
    )

    # 2) 股票族路由：equity_data_market 必须把 CNETF 留在 CNETF（不抛、不重映射）
    assert ms.equity_data_market(MARKET, None, CONTRACT_API_FAMILY) == MARKET, (
        f"`api_family='stock'` 的取数日历车道（`market_schedule.equity_data_market`）必须把 "
        f"CNETF 解析为 CNETF 自身（在岸标的，取交易所日历），不得抛 "
        f"`portfolio.marketCalendarUnsupported`、不得重映射成 USStock/HKStock"
    )

    # 3) 会话开/闭/午休/周末：与 CNStock 逐字同答，且答案本身符合中国时段
    sessions = {
        "09:35 CST 开盘中(01:35Z)": (_utc_epoch(2026, 9, 9, 1, 35), True),
        "12:05 CST 午休中(04:05Z)": (_utc_epoch(2026, 9, 9, 4, 5), False),
        "16:00 CST 收盘后(08:00Z)": (_utc_epoch(2026, 9, 9, 8, 0), False),
        "周六(01:35Z)": (_utc_epoch(2026, 9, 12, 1, 35), False),
    }
    for label, (epoch, expected_open) in sessions.items():
        now = _dt.datetime.fromtimestamp(epoch, _dt.timezone.utc)
        got = ms.is_equity_market_open(MARKET, now)
        assert got == ms.is_equity_market_open("CNStock", now), (
            f"CNETF 的会话判定必须与 CNStock 逐字同答（{label}）：实得 {got} vs {ms.is_equity_market_open('CNStock', now)}"
        )
        assert got is expected_open, (
            f"父层 W5 裁决 1 附带判据\n  -> CNETF 在 {label} 的开市判定必须 = {expected_open}"
            f"（XSHG：09:30-11:30 / 13:00-15:00 CST，午休与周末休市）；实得 {got}"
        )

    # 4) bar 的交易日 = CST 日（不是 UTC 日）：2025-09-08T17:00Z = 2025-09-09 01:00 CST
    crossing = _dt.datetime(2025, 9, 8, 17, 0, tzinfo=_dt.timezone.utc)
    import pandas as pd

    stamp = pd.Timestamp(int(_pycalendar.timegm(crossing.timetuple())), unit="s", tz="UTC")
    assert ms.equity_bar_session_date(stamp, MARKET) == _dt.date(2025, 9, 9), (
        f"CNETF 的 bar 交易日必须按 CST 归属（{stamp} = 2025-09-09 01:00 CST ⇒ 交易日 2025-09-09）；"
        f"实得 {ms.equity_bar_session_date(stamp, MARKET)}（按 UTC 归属会得到 2025-09-08）"
    )
    assert ms.equity_bar_session_date(stamp, MARKET) == ms.equity_bar_session_date(stamp, "CNStock")

    # 5) 日线收盘截止 = 中国收盘（CST 15:00 = 07:00Z）换算后的 UTC 边界
    now = _dt.datetime(2026, 9, 10, 7, 0, tzinfo=_dt.timezone.utc)
    assert ms.equity_daily_bar_cutoff(MARKET, now) == ms.equity_daily_bar_cutoff("CNStock", now), (
        "CNETF 的日线收盘截止必须与 CNStock（中国收盘 + 15min 数据延迟）逐字同值"
    )

    # 6) 未收盘 bar 过滤走交易所会话，不是"标签 + 24 小时"
    rows = [
        {"time": _utc_epoch(2026, 9, 9, 1, 35), "open": 1.0, "high": 1.1, "low": 0.9, "close": 1.05, "volume": 10},
        {"time": _utc_epoch(2026, 12, 10, 1, 35), "open": 1.0, "high": 1.1, "low": 0.9, "close": 1.05, "volume": 10},
    ]
    accepted = ms.filter_closed_equity_klines(rows, "1d", MARKET, now)
    assert accepted == ms.filter_closed_equity_klines(rows, "1d", "CNStock", now), (
        "CNETF 的已收盘 bar 过滤必须与 CNStock 逐字同结果（同一天气下的中国会话）"
    )
    assert [row["time"] for row in accepted] == [_utc_epoch(2026, 9, 9, 1, 35)], (
        f"2026-09-09 的日线在 now=2026-09-10T07:00Z 已收盘（应保留），"
        f"2026-12-10 的日线是未来（必须丢）；实得 {[row['time'] for row in accepted]}"
    )


# --------------------------------------------------------------------------- #
# T7 目录写入口：灌入脚本写入的三元组必须 = 注册表声明（脚本内禁字面量）
# T8 目录列 == 注册表声明（`qd-check-runtime.sh` 新增门禁断言的 pytest 侧同判据）
# --------------------------------------------------------------------------- #


def test_seed_script_writes_registry_taxonomy(request) -> None:
    """06 行5 的写入口必须写注册表推导值（父层裁决 2：灌入脚本内禁写字面量）。"""
    from w2_contract import EestockCatalogServer, open_test_database, run_seed_script

    db = open_test_database(request)
    script = _locate_seed_script()

    with EestockCatalogServer() as catalog:
        proc = run_seed_script(script, catalog, db=db, env_extra={"EESTOCK_BASE_URL": catalog.base_url})
    assert proc.returncode == 0, f"灌入脚本失败 rc={proc.returncode}\nstdout={proc.stdout[-800:]}\nstderr={proc.stderr[-800:]}"

    expected_product_type, expected_api_family = _registry_taxonomy(MARKET)
    rows = db.query(
        "SELECT asset_class, product_type, api_family, exchange FROM qd_market_symbols"
        " WHERE market = %s AND UPPER(symbol) = %s AND is_active = 1 ORDER BY symbol",
        (MARKET, SYMBOL),
    )
    assert rows, f"灌入后目录行缺失（脚本 rc=0 却没写行）: {rows!r}"
    for asset_class, product_type, api_family, exchange in rows:
        assert str(asset_class) == "etf", (
            f"T7：asset_class 必须来自 eestock `type`（mock 里 159776 = etf）；实得 {asset_class!r}"
        )
        assert str(product_type) == expected_product_type, (
            f"{CONTRACT_R117}\n  -> 灌入脚本写入的 product_type 必须 = 注册表声明 "
            f"{expected_product_type!r}（脚本内禁字面量）；实得 {product_type!r}"
        )
        assert str(api_family) == expected_api_family, (
            f"{CONTRACT_R117}\n  -> 灌入脚本写入的 api_family 必须 = 注册表声明 "
            f"{expected_api_family!r}；实得 {api_family!r}"
            f"（现值 'spot' 是 W2 脚本抄 crypto 惯例的字面量，eestock 线格式无 api_family）"
        )
        assert str(exchange) == "SZ", (
            f"取证 V6：159776 = 15x 前缀 ⇒ 交易所前缀 SZ（适配器自带前缀表）；实得 {exchange!r}"
        )


def test_catalog_rows_match_registry_declaration(request) -> None:
    """T8 门禁判据：CNETF 目录行的三元组必须等于注册表声明（漂移即红 = 门禁 FAIL 的 pytest 侧）。"""
    from w2_contract import open_test_database

    db = open_test_database(request)
    _insert_catalog_row(db, triplet=_registry_triplet(MARKET))

    expected = _registry_triplet(MARKET)
    rows = db.query(
        "SELECT asset_class, product_type, api_family FROM qd_market_symbols "
        "WHERE market = %s AND UPPER(symbol) = %s AND is_active = 1 ORDER BY symbol",
        (MARKET, SYMBOL),
    )
    assert rows, "目录行缺失（本用例刚插入，不该为空）"
    for row in rows:
        got = (str(row[0]).lower(), str(row[1]).lower(), str(row[2]).lower())
        assert got == expected, (
            f"{CONTRACT_R117}\n  -> 目录行 taxonomy 与注册表声明漂移：DB={got} vs 注册表={expected}"
            f"（`scripts/qd-check-runtime.sh` 的新增断言同判据：目录写入口必须写注册表推导值）"
        )


# --------------------------------------------------------------------------- #
# DSN helpers（只在 DSN 门禁下执行；全部落在 qd_test_w1 内）
# --------------------------------------------------------------------------- #


def _locate_seed_script() -> Path:
    from w2_contract import locate_seed_script

    return locate_seed_script(CONTRACT_R117)


def _insert_catalog_row(db, *, triplet: tuple) -> None:
    """按 W2 灌入脚本的写法插目录行（asset 行由 `trg_market_symbols_asset` 触发器生成）。"""
    db.query(
        "INSERT INTO qd_market_symbols (market, symbol, name, exchange, currency, market_type,"
        " instrument_id, settle_currency, asset_class, product_type, api_family, is_active)"
        " VALUES (%s, %s, %s, '', 'CNY', 'spot', '', 'CNY', %s, %s, %s, 1)",
        (MARKET, SYMBOL, f"probe {SYMBOL}", triplet[0], triplet[1], triplet[2]),
    )


def _point_app_db_at_test_db(monkeypatch: pytest.MonkeyPatch, request, db) -> None:
    """把 app 的 DB 层指向 R104 测试库（禁连生产库；跑完复位连接池）。"""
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
