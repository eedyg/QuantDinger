"""W3-verify 登记红测：CNETF 必须被行情 K 线车道的市场注册点接受。

contract: 06-contract.md 行4「`app/markets/registry.py` + `app/utils/market_visibility.py`」
  + 取证 V6「登记必须齐全五处」——本波实测出**第六处**注册点。
债账: R112（父层 2026-12-11 裁决：`VALID_MARKETS` 是第六处注册点，触点台账漏登记）。
判例: R106（实现有缺陷 ⇒ 登记命名红测并保持红，禁修、禁 skip、禁弱化断言）。

实测现状（W3-verify 真环境，原样证据）：

```
GET http://127.0.0.1:5000/api/indicator/kline?market=CNETF&symbol=159776&timeframe=1D&limit=5
HTTP 400
{"code":0,"msg":"Unsupported market 'CNETF'. Must be one of: CNStock, Crypto, Forex, Futures, HKStock, MOEX, USStock","data":null}
```

根因：`app/routes/kline.py:113` 的入口守卫调用
`app.services.market.watchlist.validate_watchlist_pair(market, symbol)`，
而 `app/services/market/watchlist.py:9` 的 `VALID_MARKETS` frozenset 未登记 `CNETF`
⇒ 请求在**抵达数据源之前**就被拒。同运行时实测对照：
`MARKET_MODULES` / `MARKET_ORDER` / `is_market_visible('CNETF')` /
`DataSourceFactory.get_source('CNETF')` 四处全为 True/可用。

本文件零网络、零 DB：`validate_watchlist_pair` 是纯函数（frozenset + 正则），
所以判据落在**函数层**，不真打 HTTP（HTTP 侧的 400 已由 e2e 规格与证据入案）。
"""

from __future__ import annotations

from typing import Any, Dict

import os
import sys

_UNIT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _UNIT_DIR not in sys.path:
    sys.path.insert(0, _UNIT_DIR)

CONTRACT_ROW4 = "contract 06-contract.md 行4 / 取证 V6「登记必须齐全」"
DEBT_R112 = "债账 R112: VALID_MARKETS 是第六处市场注册点（行情 K 线车道入口守卫）"

CNETF = "CNETF"
CNETF_SYMBOL = "159776"


def _watchlist() -> Dict[str, Any]:
    from app.services.market import watchlist

    return {
        "VALID_MARKETS": watchlist.VALID_MARKETS,
        "validate_watchlist_pair": watchlist.validate_watchlist_pair,
    }


def _registration_points() -> Dict[str, Any]:
    """The registration points contract V6 enumerates, measured in the same import."""
    from app.markets import registry
    from app.data_sources.factory import DataSourceFactory
    from app.utils.market_visibility import is_market_visible

    return {
        "MARKET_MODULES": CNETF in registry.MARKET_MODULES,
        "MARKET_ORDER": CNETF in registry.MARKET_ORDER,
        "is_market_visible": bool(is_market_visible(CNETF)),
        "factory_source": type(DataSourceFactory.get_source(CNETF)).__name__,
    }


def test_cnetf_accepted_by_watchlist_kline_endpoint() -> None:
    """`market='CNETF'` 在行情 K 线车道的入口守卫上**不得**被判 `Unsupported market`。

    判据（逐条来自契约，不新增要求）：
      ① `VALID_MARKETS` 必须登记 `CNETF`（第六处注册点）；
      ② `validate_watchlist_pair('CNETF', '159776')` 必须返回 `None`（= 受理），
         且返回串不得包含 `Unsupported market`。
    其余四处注册点（registry/visibility/factory）必须同时为真，用来证明
    「红」落在**注册点缺口**本身，而不是测试环境没配好。
    """
    wl = _watchlist()
    registered = _registration_points()

    # ① 注册点必须齐全
    assert CNETF in wl["VALID_MARKETS"], (
        f"{CONTRACT_ROW4}\n  -> {DEBT_R112}\n"
        f"  -> app/services/market/watchlist.py 的 VALID_MARKETS 实得 {sorted(wl['VALID_MARKETS'])}，"
        f"缺 {CNETF}；同 import 下其余注册点实测 = {registered}"
    )

    # ② 入口守卫必须受理
    rejection = wl["validate_watchlist_pair"](CNETF, CNETF_SYMBOL)
    assert rejection is None, (
        f"{CONTRACT_ROW4}\n  -> {DEBT_R112}\n"
        f"  -> validate_watchlist_pair({CNETF!r}, {CNETF_SYMBOL!r}) 必须返回 None（受理），"
        f"实得拒绝串 {rejection!r}；这正是 /api/indicator/kline 对 CNETF 返回 400 的根因"
    )
    assert "Unsupported market" not in str(rejection), (
        f"{CONTRACT_ROW4}\n  -> {DEBT_R112}\n  -> 入口守卫不得对 CNETF 报 Unsupported market"
    )

    # 对照：证明缺口只在第六处，其余注册点已登记（防止"环境没配好"式假红）
    assert registered == {
        "MARKET_MODULES": True,
        "MARKET_ORDER": True,
        "is_market_visible": True,
        "factory_source": "EEstckDataSource",
    }, (
        f"{CONTRACT_ROW4}\n  -> 其余注册点必须为真，红测才是钉在注册点缺口上；"
        f"实得 {registered}"
    )
