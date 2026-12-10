"""W1-red A: eestock 适配器红测。

contract: 06-contract.md 行1「新建 app/data_sources/eestock.py」—
  `class EEstckDataSource(BaseDataSource)`，`get_kline(symbol, timeframe, limit, before_time=None, after_time=None)`、
  `get_ticker`、`get_last_failure`；红测名列举的 6 条逐字实现于本文件。

覆盖的取证结论（06 契约表 V1/V2 + 04-chain L1-X / L2-X）:
  V1 volume 单位=股 vs QD=手，定档系数 100.000000（真值 15449000 -> 154490）
  V1 eestock 日 K 会返回未闭合桶（forming / forming_partial）⇒ 必须丢弃
  V2 只输出 UTC epoch 秒（容器 TZ=Asia/Shanghai 与 celery 无 TZ 差 28800 s）
  eestock parse_period 闭集 = 1m/5m/15m/30m/1h/1d/1w/1mo ⇒ 3m/4h 不支持
  eestock MAX_LIMIT=1000 ⇒ limit>1000 必须 `before` 游标分页（RFC3339）
  get_last_failure 必须把 400/404/5xx 映射成三值闭集

全部 mock（父层硬约束5）：不发任何真网络；mock 断言请求形状（URL + query 参数 + 单位换算前入参）。
运行: 见 tests/unit/conftest.py docstring。
"""

from __future__ import annotations

import datetime as _dt
from typing import Any, Dict, List

import pytest

import os
import sys

_UNIT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _UNIT_DIR not in sys.path:
    sys.path.insert(0, _UNIT_DIR)

from w1_contract import (
    CONTRACT_FORMING,
    CONTRACT_LAST_FAILURE,
    CONTRACT_PAGINATION,
    CONTRACT_TIMEFRAME,
    CONTRACT_UTC,
    CONTRACT_VOLUME,
    FAILURE_CODE_BY_STATUS,
    RFC3339_RE,
    FakeResponse,
    bar,
    bars_ascending,
    contract_fail,
    iso_utc,
    new_adapter,
)

# 取证真值（06 契约 V1 实测：eestock volume=15449000 股，QD 车道=154490 手）
EESTOCK_VOLUME_SHARES_TRUE = 15449000
QD_VOLUME_LOTS_TRUE = 154490

DAY = 86400
# eestock 日 K 时间戳样例（契约用例点名 2026-12-03T16:00:00Z = CST 次日 00:00 桶起点）
SAMPLE_TS = "2026-12-03T16:00:00Z"


def _epoch_of(iso: str) -> int:
    return int(_dt.datetime.fromisoformat(iso.replace("Z", "+00:00")).timestamp())


def _get_kline(adapter: Any, symbol: str, timeframe: str, limit: int) -> List[Dict[str, Any]]:
    """Call the contract signature; surface a missing method as a contract failure."""
    if not callable(getattr(adapter, "get_kline", None)):
        contract_fail(CONTRACT_VOLUME, f"适配器缺契约方法 get_kline：{type(adapter).__name__} 无此属性")
    try:
        rows = adapter.get_kline(symbol, timeframe, limit)
    except TypeError as exc:
        contract_fail(
            CONTRACT_VOLUME,
            f"get_kline 调用签名不符契约 (symbol, timeframe, limit, before_time=None, after_time=None): {exc}",
        )
    if not isinstance(rows, list):
        contract_fail(
            CONTRACT_VOLUME,
            f"get_kline 必须返回 list[dict]（base.py:97 六字段），实得 {type(rows).__name__}",
        )
    return rows


# ---------------------------------------------------------------------------
# contract 06 行1 / V1: volume 必须 /100，且换算只能写在适配器唯一函数里
# ---------------------------------------------------------------------------
def test_volume_divided_by_100(fake_http) -> None:
    """eestock volume=15449000(股) 必须输出 154490(手)；amount 不参与换算。"""
    adapter = new_adapter(CONTRACT_VOLUME)
    fake_http.enqueue_kline([bar(SAMPLE_TS, volume=EESTOCK_VOLUME_SHARES_TRUE)])

    rows = _get_kline(adapter, "159776", "1D", 1)

    if len(rows) != 1:
        contract_fail(CONTRACT_VOLUME, f"必须返回 1 根 bar，实得 {len(rows)}: {rows}")
    row = rows[0]
    for field in ("time", "open", "high", "low", "close", "volume"):
        if field not in row:
            contract_fail(CONTRACT_VOLUME, f"六字段 shape(base.py:97) 缺 {field!r}: {row}")

    # 鉴别力核心：100 倍单位换算。删掉换算代码 ⇒ 本断言必红（04-chain L2-X「判废」条件）。
    assert row["volume"] == pytest.approx(QD_VOLUME_LOTS_TRUE, abs=1e-9), (
        f"{CONTRACT_VOLUME}\n  -> eestock volume={EESTOCK_VOLUME_SHARES_TRUE} 股 必须换算成 "
        f"{QD_VOLUME_LOTS_TRUE} 手，实得 volume={row['volume']!r}"
        f"（比值={float(row['volume']) / EESTOCK_VOLUME_SHARES_TRUE if row['volume'] else 0:.9f}，定档=0.01）"
    )
    # 反向守卫：禁止二次换算（调用点不得再 /100）。
    assert row["volume"] != pytest.approx(QD_VOLUME_LOTS_TRUE / 100.0), (
        f"{CONTRACT_VOLUME}\n  -> 检测到 10000 倍缩量（调用点二次换算 /100），契约禁止: {row['volume']!r}"
    )
    # OHLC 自洽性（04-chain L2-X ③）
    assert row["high"] >= max(row["open"], row["close"], row["low"]), f"OHLC 自洽性破坏: {row}"
    # 请求形状（换算前入参）：GET /api/kline?code=159776&period=1d&limit<=1000
    fake_http.assert_kline_request(0, code="159776", period="1d")


# ---------------------------------------------------------------------------
# contract 06 行1 / V1: forming / forming_partial 必须剔除（未闭合桶 = 未来函数）
# ---------------------------------------------------------------------------
def test_drops_forming_bars(fake_http) -> None:
    """forming:true 与 forming_partial:true 的桶绝不能进 QD。"""
    adapter = new_adapter(CONTRACT_FORMING)
    closed_older = bar("2026-12-02T16:00:00Z", volume=15449000)
    closed_newer = bar("2026-12-03T16:00:00Z", volume=12000000)
    forming_bar = bar("2026-12-04T16:00:00Z", volume=3000000, forming=True, forming_partial=False)
    partial_bar = bar("2026-12-05T16:00:00Z", volume=1000000, forming=True, forming_partial=True)
    fake_http.enqueue_kline([closed_older, closed_newer, forming_bar, partial_bar])

    rows = _get_kline(adapter, "159776", "1D", 4)

    times = [int(r["time"]) for r in rows]
    forming_epochs = {_epoch_of(forming_bar["ts"]), _epoch_of(partial_bar["ts"])}
    assert all(t not in forming_epochs for t in times), (
        f"{CONTRACT_FORMING}\n  -> forming/forming_partial 桶混进输出: times={times} "
        f"（被禁 epoch={sorted(forming_epochs)}，即 {forming_bar['ts']} / {partial_bar['ts']}）"
    )
    assert len(rows) == 2, (
        f"{CONTRACT_FORMING}\n  -> 4 根输入（2 闭合 + 2 未闭合）必须留 2 根，实得 {len(rows)}: {rows}"
    )
    assert _epoch_of(closed_newer["ts"]) in times, (
        f"{CONTRACT_FORMING}\n  -> 丢弃 forming 时不得连坐丢掉闭合 bar: {times}"
    )


# ---------------------------------------------------------------------------
# contract 06 行1 / V2: 只输出 UTC epoch 秒（禁裸日期串；容器 TZ 差 28800 s）
# ---------------------------------------------------------------------------
def test_emits_utc_epoch_seconds(fake_http) -> None:
    """日 K 时间戳必须等于 eestock ts 的 epoch 秒（精确整数秒）。"""
    adapter = new_adapter(CONTRACT_UTC)
    fake_http.enqueue_kline([bar(SAMPLE_TS, volume=EESTOCK_VOLUME_SHARES_TRUE)])

    rows = _get_kline(adapter, "159776", "1D", 1)

    if len(rows) != 1:
        contract_fail(CONTRACT_UTC, f"必须返回 1 根 bar，实得 {len(rows)}: {rows}")
    value = rows[0]["time"]
    expected = _epoch_of(SAMPLE_TS)  # 2026-12-03T16:00:00Z 的 UTC epoch 秒
    assert isinstance(value, int) and not isinstance(value, bool), (
        f"{CONTRACT_UTC}\n  -> time 必须是 int epoch 秒（base.py:97），实得 {type(value).__name__}={value!r}"
    )
    assert value == expected, (
        f"{CONTRACT_UTC}\n  -> {SAMPLE_TS} 必须映射成 epoch 秒 {expected}，实得 {value}。"
        f"偏差={value - expected}s（本地时区 CST 典型偏差 28800s ⇒ 裸日期串/本地时区污染）"
    )
    assert value < 10_000_000_000, (
        f"{CONTRACT_UTC}\n  -> time 必须是秒不是毫秒（base.py:58 用 >1e10 判毫秒）: {value}"
    )


# ---------------------------------------------------------------------------
# contract 06 行1 / eestock parse_period 闭集: 3m 与 4h 必须硬拒
# ---------------------------------------------------------------------------
def test_timeframe_rejects_3m_and_4h(fake_http) -> None:
    """eestock 无 3m/4h 档 ⇒ 必须抛 marketData.unsupportedTimeframe，且不发请求。"""
    adapter = new_adapter(CONTRACT_TIMEFRAME)

    for timeframe in ("3m", "4H"):
        with pytest.raises(Exception) as excinfo:
            adapter.get_kline("159776", timeframe, 10)
        text = str(excinfo.value)
        assert "marketData.unsupportedTimeframe" in text, (
            f"{CONTRACT_TIMEFRAME}\n  -> timeframe={timeframe!r} 必须抛 "
            f"marketData.unsupportedTimeframe（base.py:timeframe_seconds 词表），"
            f"实得 {type(excinfo.value).__name__}: {text}"
        )
    assert not fake_http.calls, (
        f"{CONTRACT_TIMEFRAME}\n  -> 不支持的 timeframe 必须在发 HTTP 前硬拒，实得请求: {fake_http.calls}"
    )


# ---------------------------------------------------------------------------
# contract 06 行1 / eestock MAX_LIMIT=1000: limit>1000 必须 before 游标分页
# ---------------------------------------------------------------------------
def test_pagination_uses_before_cursor(fake_http) -> None:
    """limit=2500 必须拆成多页（每页 <=1000），翻页游标 `before` 必须是 RFC3339。"""
    adapter = new_adapter(CONTRACT_PAGINATION)
    base = 1_700_000_000 - (1_700_000_000 % DAY)  # 对齐到日界的 epoch 基线

    oldest_block = bars_ascending(base, 500)                      # 第 3 页（最旧 500 根）
    middle_block = bars_ascending(base + 500 * DAY, 1000)         # 第 2 页
    newest_block = bars_ascending(base + 1500 * DAY, 1000)        # 第 1 页（最新 1000 根）

    # eestock rest.rs:26 — 取满一页 ⇒ next_before = 本页最旧 ts；未取满 ⇒ null
    fake_http.enqueue_kline(newest_block, next_before=newest_block[0]["ts"])
    fake_http.enqueue_kline(middle_block, next_before=middle_block[0]["ts"])
    fake_http.enqueue_kline(oldest_block, next_before=None)

    rows = _get_kline(adapter, "159776", "1D", 2500)

    assert len(fake_http.calls) >= 3, (
        f"{CONTRACT_PAGINATION}\n  -> limit=2500 > MAX_LIMIT=1000，必须 >=3 次分页请求，"
        f"实得 {len(fake_http.calls)} 次: {[c['params'] for c in fake_http.calls]}"
    )
    for index in range(len(fake_http.calls)):
        fake_http.assert_kline_request(index, code="159776", period="1d", max_limit=1000)

    second_params = fake_http.calls[1]["params"]
    cursor = second_params.get("before")
    assert cursor is not None, (
        f"{CONTRACT_PAGINATION}\n  -> 第 2 页请求必须带 query.before 游标（KlineQuery.before），"
        f"实得 params={second_params}"
    )
    assert RFC3339_RE.match(str(cursor)), (
        f"{CONTRACT_PAGINATION}\n  -> query.before 必须是 RFC3339 串（rest.rs:22 parse_from_rfc3339，"
        f"否则 eestock 返 400），实得 {cursor!r}"
    )
    assert _epoch_of(str(cursor)) == _epoch_of(newest_block[0]["ts"]), (
        f"{CONTRACT_PAGINATION}\n  -> 游标必须等于上一页最旧 ts {newest_block[0]['ts']}，实得 {cursor!r}"
    )

    times = [int(r["time"]) for r in rows]
    assert len(times) == 2500, (
        f"{CONTRACT_PAGINATION}\n  -> 必须拼齐 2500 根，实得 {len(times)}"
    )
    assert times == sorted(set(times)), (
        f"{CONTRACT_PAGINATION}\n  -> 分页拼接结果必须严格升序且无重复（页边界重叠=重复 bar）"
    )


# ---------------------------------------------------------------------------
# contract 06 行1 签名 get_last_failure: 400 / 404 / 5xx 三值闭集映射
# ---------------------------------------------------------------------------
def test_get_last_failure_maps_400_404_5xx(fake_http) -> None:
    """HTTP 400/404/5xx 必须映射到三值闭集（取自 errors.py 既有 code 词表）。"""
    adapter = new_adapter(CONTRACT_LAST_FAILURE)
    if not callable(getattr(adapter, "get_last_failure", None)):
        contract_fail(
            CONTRACT_LAST_FAILURE,
            f"适配器缺契约方法 get_last_failure()：{type(adapter).__name__}",
        )

    seen: Dict[int, str] = {}
    for status, expected_code in FAILURE_CODE_BY_STATUS.items():
        fake_http.enqueue(FakeResponse(status, {"error": f"eestock http {status}"}))
        try:
            rows = adapter.get_kline("159776", "1D", 10)
            if rows:
                contract_fail(
                    CONTRACT_LAST_FAILURE,
                    f"HTTP {status} 不得返回任何 bar，实得 {len(rows)} 根",
                )
        except Exception:  # 允许适配器抛（factory 会 classify），get_last_failure 仍须可读
            pass

        failure = adapter.get_last_failure()
        if failure is None:
            contract_fail(
                CONTRACT_LAST_FAILURE,
                f"HTTP {status} 之后 get_last_failure() 必须返回结构化失败（factory.py:285 消费点），实得 None",
            )
        code = getattr(failure, "code", None)
        if code is None and isinstance(failure, dict):
            code = failure.get("code")
        if code is None:
            contract_fail(
                CONTRACT_LAST_FAILURE,
                f"get_last_failure() 返回值必须带 .code（errors.py:MarketDataFailure），实得 {failure!r}",
            )
        seen[status] = str(code)

    assert seen == {status: code for status, code in FAILURE_CODE_BY_STATUS.items()}, (
        f"{CONTRACT_LAST_FAILURE}\n  -> 400/404/5xx 必须分别映射成 "
        f"{FAILURE_CODE_BY_STATUS}（三值闭集，取自 app/data_sources/errors.py 既有前端契约词表），"
        f"实得 {seen}"
    )
    assert len(set(seen.values())) == 3, (
        f"{CONTRACT_LAST_FAILURE}\n  -> 三个状态码必须映射到互不相同的三个值，实得 {seen}"
    )
