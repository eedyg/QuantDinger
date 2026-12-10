"""W4 自写红测（R112）：登记 CNETF 到 `VALID_MARKETS` 时，老市场的受理行为必须一字不改。

契约 / 债账锚:
  债账 R112（`02-quantdinger-deploy-contract.md:208`）
    «`app/services/market/watchlist.py:9 VALID_MARKETS = frozenset({...})` 未含 `CNETF`
     ⇒ 行情 K 线 HTTP 车道 `GET /api/indicator/kline?market=CNETF` 恒返 400…
     处置 = 债账（W4 登记 CNETF + 命名红测…）」
  派工单 W4（R112 段）：«同文件的标的校验路径（`:21-22` 的 `Unsupported market` 与
    `CN_A_SHARE_PATTERN`）必须让 CNETF 的 6 位码通过，且**不得**改变 CNStock 既有行为
    （命名红测只断言 CNETF 被受理；加一条你自己写的红测断言 `CNStock`/`USStock` 行为不变）」
  判例 R106（红测先写先跑红，禁弱化）、判例 R107（裸 6 位码的 CNStock 推断面不许动）

零网络、零 DB：`validate_watchlist_pair` 是纯函数（frozenset + 正则 + 字符串比较）。
本文件与 `test_watchlist_market_registry.py`（既有命名红测，只读零改动）互补：
  - 既有红测钉「CNETF 被受理」（① 注册点齐全 ② 入口守卫受理）；
  - 本文件钉「CNETF 的 6 位码不被 A-share 规则吃掉」+「7 个老市场的受理结果逐字不变」。

运行:
  sudo -n docker run --rm -v "$PWD/backend_api_python:/repo" -w /repo \\
    quantdinger-backend-dev:local python -m pytest \\
    tests/unit/market/test_watchlist_legacy_market_invariance.py -q -p no:cacheprovider --no-header
"""

from __future__ import annotations

DEBT_R112 = "债账 R112: VALID_MARKETS 是第六处市场注册点（行情 K 线车道入口守卫）"
CNETF = "CNETF"
CNETF_SYMBOL = "159776"

# 老市场受理基线（改动前实测逐字；本波之后必须逐字不变）。
# 值为 None = 受理；字符串 = 必须逐字相等的拒绝串（含大小写与标点）。
LEGACY_PAIR_BASELINE = {
    ("CNStock", "600519"): None,
    ("CNStock", "159776"): None,
    ("CNStock", "159776.SZ"): None,
    ("CNStock", "BTC"): None,
    ("USStock", "AAPL"): None,
    ("USStock", "SPY"): None,
    ("USStock", "159776"): (
        "Symbol '159776' looks like a Chinese A-share code; market must be CNStock, not USStock"
    ),
    ("USStock", "600519"): (
        "Symbol '600519' looks like a Chinese A-share code; market must be CNStock, not USStock"
    ),
    ("USStock", "AAPL.HK"): (
        "Symbol 'AAPL.HK' looks like a Hong Kong stock; market must be HKStock, not USStock"
    ),
    ("HKStock", "00700.HK"): None,
    ("HKStock", "00700"): None,
    ("Crypto", "BTC/USDT"): None,
    ("Crypto", "BTC"): "Crypto symbol 'BTC' must be a BASE/QUOTE pair (e.g. BTC/USDT).",
    ("Forex", "EUR/USD"): None,
    ("Futures", "ES2506"): None,
    ("MOEX", "SBER"): None,
    # 未知市场的拒绝串是**派生面**：它逐字列出注册点集合（`', '.join(sorted(VALID_MARKETS))`），
    # 所以登记 CNETF 之后必须把 CNETF 也报出来（W4 前实测无 CNETF ⇒ 本条今日红，登记后转绿）。
    ("QuantumX", "159776"): (
        "Unsupported market 'QuantumX'. Must be one of: "
        "CNETF, CNStock, Crypto, Forex, Futures, HKStock, MOEX, USStock"
    ),
}


def _validate(market: str, symbol: str):
    from app.services.market.watchlist import validate_watchlist_pair

    return validate_watchlist_pair(market, symbol)


def _valid_markets():
    from app.services.market.watchlist import VALID_MARKETS

    return VALID_MARKETS


def test_cnetf_six_digit_code_accepted() -> None:
    """R112 的**第二道门**：注册点登记后，6 位 ETF 码不得被 A-share 规则拒。

    既有命名红测只断言「CNETF 被受理」；只登记市场名（S8 第一道门）时本条仍会红，
    因为 `CN_A_SHARE_PATTERN` 会把 `159776` 判成 A 股码（`app/services/market/watchlist.py:25`）。
    """
    rejection = _validate(CNETF, CNETF_SYMBOL)
    assert rejection is None, (
        f"{DEBT_R112}\n  -> validate_watchlist_pair({CNETF!r}, {CNETF_SYMBOL!r}) 必须受理（返回 None）；"
        f"实得 {rejection!r}。登记 VALID_MARKETS 只放开第一道门，"
        f"6 位 ETF 码还需 A-share 规则放行（CNETF 的正字形态就是裸 6 位码，registry symbol_hint={CNETF_SYMBOL!r}）"
    )


def test_cnetf_registered_in_valid_markets() -> None:
    """第六处注册点必须登记 CNETF（与命名红测同判据，独立文件防弱化）。"""
    assert CNETF in _valid_markets(), (
        f"{DEBT_R112}\n  -> VALID_MARKETS 实得 {sorted(_valid_markets())}，缺 {CNETF}"
    )


def test_legacy_market_pair_validation_unchanged() -> None:
    """派工单要求的自写红测：`CNStock`/`USStock` 等老市场的受理/拒绝串必须逐字不变。"""
    drift = []
    for (market, symbol), expected in LEGACY_PAIR_BASELINE.items():
        got = _validate(market, symbol)
        if got != expected:
            drift.append(f"({market!r}, {symbol!r}): expected {expected!r} got {got!r}")
    assert not drift, (
        f"{DEBT_R112}\n  -> 登记 CNETF 不得改变老市场受理面（派工单「不得改变 CNStock 既有行为」）；"
        f"漂移项: {drift}"
    )


def test_legacy_markets_still_all_present() -> None:
    """老市场一个都不许被登记动作挤掉。"""
    legacy = {"Crypto", "USStock", "CNStock", "HKStock", "Forex", "Futures", "MOEX"}
    assert legacy.issubset(_valid_markets()), (
        f"{DEBT_R112}\n  -> 老市场子集必须仍在 VALID_MARKETS 内，实得 {sorted(_valid_markets())}"
    )
