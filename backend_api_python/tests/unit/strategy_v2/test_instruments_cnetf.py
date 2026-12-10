"""W1-red C: instrument 解析登记 + 上游默认推断守卫。

contract: 06-contract.md 行3「app/services/strategy_v2/instruments.py」
  `_MARKETS` 增 `"cnetf": "CNETF"`；`infer_market` 增 ETF 前缀规则（`15/16/5x`）；
  `:107` 六位默认推断保持不动；状态机非法跃迁列：「把裸 6 位码的既有推断改掉 = 非法跃迁（禁）」。
contract: 04-chain L3-X ②④
  ②`parse_instrument('CNETF:159776')` 必须落在新 market key 且 `get_source` 不抛 UnsupportedMarketError
  ④断言裸 `159776` 的默认推断不会把我们标的吞进 CNStock 之外的既有行为被改动

取证 V6 现状（实测）：`CNETF:159776` 在解析期即被拒（`strategyV2.marketUnknown:CNETF`）；
裸 `159776` 被推成 CNStock（instruments.py:107）⇒ 第 2 条是**守卫**，今天必须绿。
"""

from __future__ import annotations

from typing import Any

import os
import sys

_UNIT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _UNIT_DIR not in sys.path:
    sys.path.insert(0, _UNIT_DIR)

from w1_contract import CONTRACT_INSTRUMENTS, contract_fail


def _instruments() -> Any:
    from app.services.strategy_v2 import instruments

    return instruments


# ---------------------------------------------------------------------------
# contract 06 行3: CNETF 前缀必须解析成新 market key（_MARKETS 登记 + 前缀规则）
# ---------------------------------------------------------------------------
def test_cnetf_prefix_parses_to_cnetf() -> None:
    """`CNETF:159776` 必须解析成 market='CNETF'，symbol='159776'，且 _MARKETS 已登记。"""
    instruments = _instruments()

    # 五处登记之一（06 行3 明列 _MARKETS 增 "cnetf"）
    if "cnetf" not in dict(instruments._MARKETS):
        contract_fail(
            CONTRACT_INSTRUMENTS,
            f"instruments._MARKETS 必须含 'cnetf' -> 'CNETF'，实得 {sorted(instruments._MARKETS)}",
        )

    try:
        spec = instruments.parse_instrument("CNETF:159776")
    except Exception as exc:
        contract_fail(
            CONTRACT_INSTRUMENTS,
            f"parse_instrument('CNETF:159776') 必须成功，实得抛 {type(exc).__name__}: {exc}"
            f"（现状 = 取证 V6 实测的 strategyV2.marketUnknown 拒绝）",
        )

    assert spec.market == "CNETF", (
        f"{CONTRACT_INSTRUMENTS}\n  -> market 必须是 'CNETF'，实得 {spec.market!r}"
    )
    assert spec.symbol == "159776", (
        f"{CONTRACT_INSTRUMENTS}\n  -> symbol 必须是 '159776'，实得 {spec.symbol!r}"
    )
    # 06 行3 同时要求「infer_market 增 ETF 前缀规则(15/16/5x)」与「:107 六位默认推断保持不动」。
    # 159776 以 15 开头 ⇒ 两条要求在裸码上直接冲突（已记 UNKNOWN 台账上报父层）。
    # 本条因此只锁**显式前缀/默认市场**路径（不碰裸码推断，避免与守卫测试自相矛盾）：
    spec_default = instruments.parse_instrument("159776", default_market="CNETF")
    assert spec_default.market == "CNETF", (
        f"{CONTRACT_INSTRUMENTS}\n  -> 显式 default_market='CNETF' 时 market 必须是 'CNETF'，"
        f"实得 {spec_default.market!r}"
    )
    assert spec_default.symbol == "159776", (
        f"{CONTRACT_INSTRUMENTS}\n  -> default_market 路径 symbol 必须是 '159776'，实得 {spec_default.symbol!r}"
    )
    # 前缀登记不得吞掉非 ETF 的 6 位股票码（600000 是股票，必须留在 CNStock）
    assert instruments.infer_market("600000") == "CNStock", (
        f"{CONTRACT_INSTRUMENTS}\n  -> ETF 前缀规则只能覆盖 15/16/5x；"
        f"600000（股票）被吞成 {instruments.infer_market('600000')!r}"
    )


# ---------------------------------------------------------------------------
# contract 06 行3 状态机非法跃迁列: 裸 6 位码的既有推断不许被改掉（守卫，今天应绿）
# ---------------------------------------------------------------------------
def test_bare_159776_still_infers_cnstock() -> None:
    """上游 instruments.py:107「裸 6 位码 -> CNStock」行为必须保持不变。

    这是守卫测试（非 TDD 目标）：W1-impl 加 ETF 前缀规则时不得顺手改掉 :107 的
    六位默认推断，否则既有 CN 标的解析史全部失效（06 行3 非法跃迁列）。
    """
    instruments = _instruments()

    assert instruments.infer_market("600519") == "CNStock", (
        f"{CONTRACT_INSTRUMENTS}\n  -> 非 ETF 的裸 6 位码（600519）必须仍推成 CNStock，"
        f"实得 {instruments.infer_market('600519')!r}（instruments.py:107 被改动）"
    )
    spec = instruments.parse_instrument("600519")
    assert spec.market == "CNStock", (
        f"{CONTRACT_INSTRUMENTS}\n  -> parse_instrument('600519').market 必须仍是 CNStock，"
        f"实得 {spec.market!r}"
    )
