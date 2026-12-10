"""W1-red shared helpers: contract references, adapter loader, eestock wire builders.

contract: 06-contract.md — 本模块只做两件事：
1) 把「契约条目」写进失败信息，让红测输出可读（每条 FAILED 都指回 06 契约某行）。
2) 提供 eestock 线格式（BarDto / KlineResponse）构造器，全部 mock，零真网络。

eestock 线格式正源（只读取证，不改）:
  crates/web/src/dto.rs:17  KlineQuery{code, period, before, limit}
  crates/web/src/dto.rs:9   MAX_LIMIT = 1000
  crates/web/src/dto.rs:723 BarDto{ts, open, high, low, close, volume, amount, forming, forming_partial, source}
  crates/web/src/dto.rs:753 KlineResponse{code, period, bars, next_before}
  crates/web/src/rest.rs:31 get_kline: before 必须是 RFC3339；limit clamp(1, MAX_LIMIT)
"""

from __future__ import annotations

import datetime as _dt
import importlib
from typing import Any, Dict, List, Optional

try:  # 主机运行器（F 上游零 diff 守卫）可无 requests/网络依赖
    import requests

    _HTTP_ERROR = requests.HTTPError
except ImportError:  # pragma: no cover - host runner without requests installed
    requests = None  # type: ignore[assignment]
    _HTTP_ERROR = RuntimeError

# ---- 契约条目常量（06-contract.md 行号 -> 本波用途） ------------------------

CONTRACT_VOLUME = "contract 06 行1(新建 app/data_sources/eestock.py) / 取证 V1: volume 单位=股, QD=手, 必须 volume/100 且 amount 不换算"
CONTRACT_FORMING = "contract 06 行1 / 取证 V1: 必须丢弃 forming / forming_partial 为真的 bar(未闭合桶=未来函数)"
CONTRACT_UTC = "contract 06 行1 / 取证 V2: 适配器只输出 UTC epoch 秒, 禁输出裸日期串"
CONTRACT_TIMEFRAME = "contract 06 行1 / eestock parse_period 闭集=1m/5m/15m/30m/1h/1d/1w/1mo: 3m 与 4h 必须抛 marketData.unsupportedTimeframe"
CONTRACT_PAGINATION = "contract 06 行1 / eestock MAX_LIMIT=1000: limit>1000 必须游标分页, before 必须转 RFC3339"
CONTRACT_LAST_FAILURE = "contract 06 行1(签名 get_last_failure): 400/404/5xx 必须映射到三值闭集"
CONTRACT_FACTORY = "contract 06 行2(app/data_sources/factory.py): CNETF 必须解析到 eestock 适配器; 空/未知 key 降级 Crypto = 非法跃迁"
CONTRACT_INSTRUMENTS = "contract 06 行3(app/services/strategy_v2/instruments.py): _MARKETS 增 cnetf + infer_market 增 ETF 前缀规则; :107 六位默认推断保持不动"
CONTRACT_VISIBILITY = "contract 06 行4(app/markets/registry.py + app/utils/market_visibility.py): MarketModule(CNETF, asset_class=etf) + MARKET_ORDER + _KNOWN_MARKETS 登记; 未登记 _KNOWN_MARKETS 却宣称可见 = 非法跃迁"
CONTRACT_DISCLOSURE = "contract 06 行7(披露落点): 回测响应 executionAssumptions.cnTradingRules 必须存在且不可被配置关闭"
CONTRACT_ZERO_DIFF = "contract 06 行3 / 04-chain L3-I1: 上游 equity.py 与 equity_data.py 必须零 diff"

# 06 契约行7 逐字值（披露键闭值，禁改写）
CN_TRADING_RULES_ABSENT = (
    "absent:board_lot,minimum_buy,t_plus_one,price_limit,"
    "suspension,stamp_duty,transfer_fee"
)

EESTOCK_MODULE = "app.data_sources.eestock"
# 06 契约行1 写 `EEstckDataSource`，02-touchpoints.md S01 写 `EEstockDataSource`。
# 两处拼写在契约层不一致（已上报父层），红测按候选集解析，避免把「拼写漂移」误报成「实现缺失」。
EESTOCK_CLASS_CANDIDATES = ("EEstckDataSource", "EEstockDataSource", "EestockDataSource")

# 06 契约行1 get_last_failure 的三值闭集，取值取自上游既有前端契约词表
# app/data_sources/errors.py:classify_market_data_failure 的 code 闭集（禁自创码）。
FAILURE_CODE_BY_STATUS = {
    400: "no_market_data",
    404: "symbol_not_found",
    503: "exchange_unavailable",
}

RFC3339_RE = __import__("re").compile(
    r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(\.\d+)?(Z|z|[+-]\d{2}:\d{2})$"
)


def contract_fail(contract: str, detail: str) -> None:
    """Raise AssertionError so pytest prints FAILED (not collection ERROR)."""
    raise AssertionError(f"{contract}\n  -> {detail}")


def load_eestock_source_class(contract: str) -> type:
    """Resolve the adapter class named by 06 契约行1.

    Import failure is converted to an AssertionError so every contract case
    reports as a real FAILED line with the contract reference attached.
    """
    try:
        module = importlib.import_module(EESTOCK_MODULE)
    except ImportError as exc:
        contract_fail(
            contract,
            f"生产模块 {EESTOCK_MODULE} 尚不存在（W1-impl 未做），import 失败: {type(exc).__name__}: {exc}",
        )
    for name in EESTOCK_CLASS_CANDIDATES:
        cls = getattr(module, name, None)
        if isinstance(cls, type):
            return cls
    found = sorted(n for n in vars(module) if n and n[0].isupper())
    contract_fail(
        contract,
        f"{EESTOCK_MODULE} 内未找到契约类名 {list(EESTOCK_CLASS_CANDIDATES)}；模块内已有公开类: {found}",
    )


def new_adapter(contract: str) -> Any:
    """Instantiate the adapter with no arguments (无状态, 06 契约行1 状态机列)."""
    cls = load_eestock_source_class(contract)
    try:
        return cls()
    except TypeError as exc:  # 构造签名不在契约内
        contract_fail(contract, f"{cls.__name__}() 构造失败（契约要求无状态可零参构造）: {exc}")


def bar(
    ts: str,
    *,
    open_: float = 1.234,
    high: float = 1.345,
    low: float = 1.123,
    close: float = 1.300,
    volume: int = 15449000,
    amount: float = 19876543.21,
    forming: bool = False,
    forming_partial: bool = False,
) -> Dict[str, Any]:
    """One eestock `BarDto` (crates/web/src/dto.rs:723) in wire shape."""
    return {
        "ts": ts,
        "open": open_,
        "high": high,
        "low": low,
        "close": close,
        "volume": volume,
        "amount": amount,
        "forming": forming,
        "forming_partial": forming_partial,
    }


def iso_utc(epoch_seconds: int) -> str:
    return _dt.datetime.fromtimestamp(int(epoch_seconds), _dt.timezone.utc).strftime(
        "%Y-%m-%dT%H:%M:%SZ"
    )


def bars_ascending(
    first_ts_epoch: int, count: int, step_secs: int = 86400
) -> List[Dict[str, Any]]:
    """`count` closed bars, ascending, all forming:false (eestock wire shape)."""
    return [bar(iso_utc(first_ts_epoch + i * step_secs), volume=1000 + i) for i in range(count)]


class FakeResponse:
    """Minimal stand-in for ``requests.Response``."""

    def __init__(self, status_code: int = 200, payload: Any = None, text: str = "") -> None:
        self.status_code = int(status_code)
        self._payload = payload
        self.text = text if text else ("" if payload is None else str(payload))
        self.content = self.text.encode("utf-8")
        self.headers: Dict[str, str] = {"Content-Type": "application/json"}
        self.url = ""
        self.encoding = "utf-8"
        self.reason = "OK" if self.status_code < 400 else "Error"

    def json(self) -> Any:
        if self._payload is None:
            raise ValueError("no JSON body")
        return self._payload

    def raise_for_status(self) -> None:
        if self.status_code >= 400:
            raise _HTTP_ERROR(
                f"{self.status_code} Client Error: {self.reason} for url: {self.url}",
                response=self,
            )

    def close(self) -> None:  # pragma: no cover - session teardown
        return None

    def __enter__(self) -> "FakeResponse":  # pragma: no cover - context manager use
        return self

    def __exit__(self, *exc: Any) -> bool:
        return False


class FakeHTTP:
    """Recording fake for ``requests.Session.request`` (covers requests.get / session.request).

    Asserts request *shape*: URL path + query params, before any unit conversion.
    """

    def __init__(self) -> None:
        self.calls: List[Dict[str, Any]] = []
        self._queue: List[FakeResponse] = []
        self._default = FakeResponse(500, {"error": "unconfigured fake: no queued page"})

    def enqueue(self, *responses: FakeResponse) -> None:
        self._queue.extend(responses)

    def enqueue_kline(self, bars: List[Dict[str, Any]], next_before: Optional[str] = None) -> FakeResponse:
        return self.enqueue_and_return(
            FakeResponse(200, {"code": "159776", "period": "1d", "bars": bars, "next_before": next_before})
        )

    def enqueue_and_return(self, response: FakeResponse) -> FakeResponse:
        self._queue.append(response)
        return response

    @property
    def remaining(self) -> int:
        return len(self._queue)

    def dispatch(self, session: Any, method: str, url: str, **kwargs: Any) -> FakeResponse:
        params = kwargs.get("params")
        self.calls.append(
            {
                "method": str(method).upper(),
                "url": str(url),
                "params": dict(params) if isinstance(params, dict) else params,
                "kwargs": kwargs,
            }
        )
        response = self._queue.pop(0) if self._queue else self._default
        response.url = str(url)
        return response

    # ---- request-shape assertions (父层条件5: mock 必须断言请求形状) ----
    def assert_kline_request(
        self, index: int, *, code: str = "159776", period: str = "1d", max_limit: int = 1000
    ) -> Dict[str, Any]:
        if index >= len(self.calls):
            contract_fail(
                CONTRACT_PAGINATION,
                f"期望至少 {index + 1} 次 eestock HTTP 请求，实得 {len(self.calls)} 次: {self.calls}",
            )
        call = self.calls[index]
        url = call["url"]
        if "/api/kline" not in url:
            contract_fail(
                CONTRACT_PAGINATION,
                f"第 {index} 次请求 URL 必须命中 eestock /api/kline（crates/web/src/lib.rs:30），实得 url={url!r}",
            )
        params = call["params"]
        if not isinstance(params, dict):
            contract_fail(
                CONTRACT_PAGINATION,
                f"第 {index} 次请求必须用 query 参数（KlineQuery），实得 params={params!r}",
            )
        if str(params.get("code") or "") != code:
            contract_fail(
                CONTRACT_PAGINATION,
                f"第 {index} 次请求 query.code 必须是 {code!r}（KlineQuery.code），实得 {params.get('code')!r}",
            )
        if str(params.get("period") or "") != period:
            contract_fail(
                CONTRACT_TIMEFRAME,
                f"第 {index} 次请求 query.period 必须是 {period!r}（eestock parse_period 闭集），实得 {params.get('period')!r}",
            )
        limit = params.get("limit")
        try:
            limit_value = int(limit)  # type: ignore[arg-type]
        except (TypeError, ValueError):
            contract_fail(
                CONTRACT_PAGINATION,
                f"第 {index} 次请求 query.limit 必须是整数（KlineQuery.limit），实得 {limit!r}",
            )
            limit_value = -1
        if not (1 <= limit_value <= max_limit):
            contract_fail(
                CONTRACT_PAGINATION,
                f"第 {index} 次请求 query.limit 必须落在 [1,{max_limit}]（eestock dto.rs:9 MAX_LIMIT=1000），实得 {limit_value}",
            )
        return call
