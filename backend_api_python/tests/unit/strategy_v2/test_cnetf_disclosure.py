"""W1-red E: 规则缺失披露（TDD 目标）+ QD 工厂车道现状特征化（非 TDD 目标）。

contract: 06-contract.md 行7「披露落点（回测响应装饰 + 适配器元数据）」
  `executionAssumptions.cnTradingRules = "absent:board_lot,minimum_buy,t_plus_one,price_limit,suspension,stamp_duty,transfer_fee"`
  状态机非法跃迁列：「披露键可被配置关闭 = 非法跃迁（禁）」。
contract: 04-chain L5-X
  ①回测响应必须携带规则缺失披露键，值落在闭集内（缺披露即红）
  ②特征化断言记录 QD 现状——买入 150 股**不被取整**、当日买**可当日卖**、过户费**为 0**
    （用于阻止任何人声称「按 A股 规则计过费」；05-D9 / 取证 V4）
  ③披露缺失 + 现状断言同时失效 ⇒ 判测试无鉴别力

第 1 条是 TDD 目标（现在必须红）。
第 2 条是**特征化测试（characterization test），不是 TDD 目标**，允许现在绿：
  它把「工厂车道帧内无 equity_model ⇒ board_lot / t_plus_one / 过户费 / 印花税全不生效」
  钉成断言，任何将来声称「CNETF 回测已按 A股 规则计费」的人必须先让这条变红并改契约。
  若实现给帧补上 equity_model（规则真生效），本条**必须变红**（现状不再成立），
  这正是它作为特征化守卫的鉴别力所在。
"""

from __future__ import annotations

import ast
from pathlib import Path
from typing import Any, Dict, List

import pandas as pd
import pytest

import os
import sys

_UNIT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _UNIT_DIR not in sys.path:
    sys.path.insert(0, _UNIT_DIR)

from w1_contract import CN_TRADING_RULES_ABSENT, CONTRACT_DISCLOSURE, contract_fail

DISCLOSURE_KEY = "cnTradingRules"


def _service_source() -> Path:
    from app.services.strategy_v2 import service as service_module

    return Path(str(service_module.__file__))


def _execution_assumptions_assignment() -> ast.Assign:
    """Locate `result["executionAssumptions"] = {...}` in the backtest service."""
    tree = ast.parse(_service_source().read_text(encoding="utf-8"))
    for node in ast.walk(tree):
        if not isinstance(node, ast.Assign):
            continue
        for target in node.targets:
            if (
                isinstance(target, ast.Subscript)
                and isinstance(target.slice, ast.Constant)
                and target.slice.value == "executionAssumptions"
            ):
                return node
    contract_fail(
        CONTRACT_DISCLOSURE,
        "在 app/services/strategy_v2/service.py 内找不到 "
        '`result["executionAssumptions"] = {...}` 落点（披露落点被改名/搬走 ⇒ 契约条目失效，'
        "必须重新取证，不许静默通过）",
    )


# ---------------------------------------------------------------------------
# contract 06 行7 / L5-X ①: 披露键必须存在，值含 absent:board_lot，且不可被配置关闭
# ---------------------------------------------------------------------------
def test_backtest_response_discloses_missing_cn_rules() -> None:
    """回测响应的 executionAssumptions 必须含 cnTradingRules，值含 `absent:board_lot`。

    W1 阶段零 DB（父层硬约束6）⇒ 不跑真回测服务，改为对披露落点做 AST 断言：
    键存在 + 值等于契约逐字串 + 值必须是**无条件常量**（不可被 env / 开关关掉）。
    行为级（真回测响应）覆盖归 W2（独立测试库 + 真回测授权）。
    """
    assign = _execution_assumptions_assignment()
    literal = assign.value
    if not isinstance(literal, ast.Dict):
        contract_fail(
            CONTRACT_DISCLOSURE,
            f"executionAssumptions 赋值右侧必须是 dict 字面量，实得 {type(literal).__name__}",
        )

    keys = [
        key.value
        for key in literal.keys
        if isinstance(key, ast.Constant) and isinstance(key.value, str)
    ]
    if DISCLOSURE_KEY not in keys:
        contract_fail(
            CONTRACT_DISCLOSURE,
            f"executionAssumptions 必须含披露键 {DISCLOSURE_KEY!r}（缺披露即红，04-chain L5-X ①）；"
            f"实得键集 {sorted(keys)}",
        )

    index = keys.index(DISCLOSURE_KEY)
    value_node = literal.values[index]
    assert isinstance(value_node, ast.Constant) and isinstance(value_node.value, str), (
        f"{CONTRACT_DISCLOSURE}\n  -> 披露值必须是常量字符串（状态机非法跃迁列：「披露键可被配置关闭 = "
        f"非法跃迁」）。实得 {type(value_node).__name__} = 受条件/env 控制 ⇒ 披露形同虚设"
    )
    value = str(value_node.value)
    assert "absent:board_lot" in value, (
        f"{CONTRACT_DISCLOSURE}\n  -> 披露值必须含 'absent:board_lot'，实得 {value!r}"
    )
    assert value == CN_TRADING_RULES_ABSENT, (
        f"{CONTRACT_DISCLOSURE}\n  -> 披露值必须逐字等于契约闭值 "
        f"{CN_TRADING_RULES_ABSENT!r}，实得 {value!r}"
    )


# ---------------------------------------------------------------------------
# contract 06 行7 / L5-X ②: 特征化测试（非 TDD 目标，允许现在绿）
# ---------------------------------------------------------------------------
def test_characterization_no_lot_rounding_no_tplus1_zero_transfer_fee() -> None:
    """特征化 QD 工厂车道现状：150 股不被取整、当日买可当日卖、过户费=0。

    为什么现在就该绿：05-D9 + 取证 V4 已定档「工厂车道帧内无 equity_model ⇒ CN 撮合规则
    与权益费全部不生效，成本只剩 notional*commission」。本条把该现状钉成可执行断言。
    它不是 TDD 目标：W1-impl 不会让它变绿，它已经绿；它变红的唯一合法原因是
    「有人真的实现了 CN 规则/费率」——那时必须回到契约层重开 D9。
    """
    from app.services.strategy_v2 import StrategyV2BacktestRunner
    # 前置条件显式化（已记 UNKNOWN 台账 U13 上报父层，属工具层缺口，不在本车道修）：
    # 实测同一输入下 `python` 直跑 = 10 笔成交；`python -m pytest` 直跑 = 0 笔成交；
    # 且在 pytest 下成交只在本文件先导入过 app.markets.registry 时才出现
    # （production 侧 runner 存在 import / 运行时 env 状态耦合）。
    # 特征化测试必须把前置条件钉死，否则顺序敏感会造成假绿/假红。
    # 本用例的判定命令 = §2.4 canonical 全量套件命令（markets 先于 strategy_v2，实测 GREEN）；
    # 交叉验证命令 = 纯 python 运行器（无该耦合，实测 GREEN），两条都写进报告。
    import app.markets.registry  # noqa: F401

    commission = 0.001
    index = pd.date_range("2026-01-05", periods=6, freq="1D")
    prices = [1.5, 1.6, 1.7, 1.8, 1.9, 2.0]
    frames = {
        "Forex:EURUSD": pd.DataFrame(
            {
                "open": prices,
                "high": [p + 0.05 for p in prices],
                "low": [p - 0.05 for p in prices],
                "close": prices,
                "volume": [1_000_000.0] * len(prices),
            },
            index=index,
        )
    }
    # 同一根 bar 内先买 150 再卖 150：T+1 若生效，卖单必被拒/缩量。
    code = """
def initialize(context):
    context.set_universe(["Forex:EURUSD"])
    context.subscribe(frequency="1d")

def handle_data(context, data):
    order("EURUSD", 150)
    order("EURUSD", -150)
"""
    result = StrategyV2BacktestRunner(
        code=code,
        frames=frames,
        initial_capital=100_000.0,
        commission=commission,
        slippage=0.0,
    ).run()

    executions: List[Dict[str, Any]] = list(result.get("executions") or result.get("rawTrades") or [])
    if not executions:
        contract_fail(
            CONTRACT_DISCLOSURE,
            "特征化基线取不到任何成交（帧/沙箱前置条件变了），需重新取证后更新本测试",
        )

    buys = [e for e in executions if str(e.get("side")) == "buy"]
    sells = [e for e in executions if str(e.get("side")) == "sell"]
    if not buys or not sells:
        contract_fail(
            CONTRACT_DISCLOSURE,
            f"特征化基线需要同日买卖双向成交，实得 buys={len(buys)} sells={len(sells)}",
        )

    # ① 无 board_lot 取整：150 股原样成交（A股 ETF 现实是 100 股一手，必须被取整到 100/200）
    quantities = sorted({float(e.get("quantity") or 0.0) for e in executions})
    assert quantities == [150.0], (
        f"{CONTRACT_DISCLOSURE}\n  -> 特征化现状被破坏：工厂车道不做 board_lot 取整，"
        f"150 必须原样成交，实得成交数量集合 {quantities}"
        f"（若已实现 100 股一手规则 ⇒ 现状结论失效，回契约层重开 D9）"
    )

    # ② 无 t_plus_one：同一时间戳内买入 + 卖出都成交（A股 ETF 现实是 T+1，当日买不可当日卖）
    buy_times = {str(e.get("time")) for e in buys}
    sell_times = {str(e.get("time")) for e in sells}
    same_day_pairs = buy_times & sell_times
    assert same_day_pairs, (
        f"{CONTRACT_DISCLOSURE}\n  -> 特征化现状被破坏：当日买必须可当日卖（无 T+1 闸门），"
        f"实得 buy_times={sorted(buy_times)} sell_times={sorted(sell_times)}"
    )

    # ③ 过户费 / 印花税为 0：成本只剩 notional*commission，无 fee_components
    for execution in executions:
        notional = float(execution.get("notional") or 0.0)
        fee = float(execution.get("commission") or 0.0)
        assert fee == pytest.approx(notional * commission, rel=1e-9), (
            f"{CONTRACT_DISCLOSURE}\n  -> 特征化现状被破坏：过户费/印花税必须为 0，"
            f"成本必须只剩 notional*commission={notional * commission}，实得 fee={fee}"
            f"（runtime.py:1212 是 `fee = notional * self.commission`）"
        )
        assert not execution.get("fee_components"), (
            f"{CONTRACT_DISCLOSURE}\n  -> 特征化现状被破坏：无 equity_model ⇒ 不得出现费用分项表"
            f"（过户费/印花税分项），实得 fee_components={execution.get('fee_components')!r}"
        )
        assert not execution.get("equity_model"), (
            f"{CONTRACT_DISCLOSURE}\n  -> 帧内出现 equity_model 列 = 工厂车道前提变了（04-chain L5-B）："
            f"本特征化结论作废，必须回契约层重开 D9"
        )
