"""W1-red B: 工厂登记 + 「空 market 绝不返回 Crypto 行」鉴别力红测。

contract: 06-contract.md 行2「app/data_sources/factory.py」
  `_create_source` 追加 `elif market == 'CNETF':`；`_MARKET_ALIASES` 增 `"cnetf": "CNETF"`；
  `_CANONICAL_MARKETS` 增 `"CNETF"`；状态机非法跃迁列：「空/未知 key 降级 Crypto = 非法跃迁（禁）」。
contract: 04-chain L1-I1「一个 market key 只绑一个真值源；空/未知 key 必须硬失败，绝不静默返回他源数据」

本文件第 2 条是本波最关键的一条鉴别力测试：它守的是「用户在 ETF 图上看到币价」这个失败模式
（04-chain L1-F ①）。
"""

from __future__ import annotations

from typing import Any

import os
import sys

_UNIT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _UNIT_DIR not in sys.path:
    sys.path.insert(0, _UNIT_DIR)

from w1_contract import (
    CONTRACT_FACTORY,
    contract_fail,
    load_eestock_source_class,
)

CRYPTO_SOURCE_NAMES = {"CryptoDataSource", "NativeCryptoDataSource"}
CRYPTO_SOURCE_ATTRS = {"Crypto", "crypto", "binance", "okx", "native_crypto"}


def _factory() -> Any:
    from app.data_sources.factory import DataSourceFactory

    return DataSourceFactory


def _is_crypto_source(source: Any) -> bool:
    """Structural detection of a crypto-backed source (no crypto rows in W1)."""
    cls = type(source)
    if cls.__name__ in CRYPTO_SOURCE_NAMES:
        return True
    module = str(getattr(cls, "__module__", "") or "")
    if module.endswith("data_sources.crypto") or module.endswith("data_sources.native_crypto"):
        return True
    name = str(getattr(source, "name", "") or "")
    return name in CRYPTO_SOURCE_ATTRS


# ---------------------------------------------------------------------------
# contract 06 行2: CNETF 必须解析到 eestock 适配器（五处登记的 factory 三处）
# ---------------------------------------------------------------------------
def test_cnetf_resolves_to_eestock_source() -> None:
    """get_source('CNETF') 必须返回 eestock 适配器实例，且别名/规范集登记齐全。"""
    factory = _factory()
    eestock_cls = load_eestock_source_class(CONTRACT_FACTORY)

    # _CANONICAL_MARKETS 登记（契约明列）
    if "CNETF" not in tuple(factory._CANONICAL_MARKETS):
        contract_fail(
            CONTRACT_FACTORY,
            f"factory._CANONICAL_MARKETS 必须含 'CNETF'，实得 {factory._CANONICAL_MARKETS}",
        )
    # _MARKET_ALIASES 登记（契约明列 "cnetf": "CNETF"）
    from app.data_sources import factory as factory_module

    if factory_module._MARKET_ALIASES.get("cnetf") != "CNETF":
        contract_fail(
            CONTRACT_FACTORY,
            "factory._MARKET_ALIASES['cnetf'] 必须等于 'CNETF'，实得 "
            f"{factory_module._MARKET_ALIASES.get('cnetf')!r}",
        )
    assert factory.normalize_market("cnetf") == "CNETF", (
        f"{CONTRACT_FACTORY}\n  -> normalize_market('cnetf') 必须是 'CNETF'，"
        f"实得 {factory.normalize_market('cnetf')!r}"
    )

    # _create_source 分支（契约明列）
    try:
        source = factory.get_source("CNETF")
    except Exception as exc:
        contract_fail(
            CONTRACT_FACTORY,
            f"get_source('CNETF') 必须返回 eestock 适配器，实得抛 "
            f"{type(exc).__name__}: {exc}（_create_source 缺 'CNETF' 分支 ⇒ 落 "
            f"factory.py:208 raise UnsupportedMarketError）",
        )
    assert isinstance(source, eestock_cls), (
        f"{CONTRACT_FACTORY}\n  -> get_source('CNETF') 必须返回 eestock 适配器实例"
        f"（{eestock_cls.__module__}.{eestock_cls.__name__}），实得 "
        f"{type(source).__module__}.{type(source).__name__}"
    )
    assert not _is_crypto_source(source), (
        f"{CONTRACT_FACTORY}\n  -> CNETF 绑到 Crypto 源 = L1-I1 破坏: {type(source).__name__}"
    )


# ---------------------------------------------------------------------------
# contract 06 行2 状态机非法跃迁列 / 04-chain L1-I1 + L1-X ①（最关键鉴别力）
# ---------------------------------------------------------------------------
def test_empty_market_never_returns_crypto_rows(fake_http) -> None:
    """空 / 未知 market key 必须硬失败，绝不静默降级成 Crypto，绝不返回任何 Crypto 行。

    现状（上游 factory.py:116-127 + :124 `return "Crypto"`）就是静默降级 ⇒ 本条必须红。
    判废条件：实现被删后测试仍绿 ⇒ 无鉴别力。故断言三层：解析值、源类型、行内容。
    """
    from app.data_sources.errors import UnsupportedMarketError

    factory = _factory()
    illegal_keys = ["", "   ", "not-a-market", "cnetf-typo"]

    for key in illegal_keys:
        normalized = factory.normalize_market(key)
        assert normalized != "Crypto", (
            f"{CONTRACT_FACTORY}\n  -> 非法跃迁：空/未知 key {key!r} 降级成 'Crypto'"
            f"（factory.py:124 `return \"Crypto\"`）。契约禁：一个 market key 只绑一个真值源，"
            f"空/未知 key 必须硬失败（04-chain L1-I1）"
        )

        try:
            source = factory.get_source(key)
        except UnsupportedMarketError:
            continue  # 契约要求的硬失败
        except Exception as exc:  # 其它异常也算「不返回 Crypto 数据」，但记录以便审查
            assert not _is_crypto_source(exc), (
                f"{CONTRACT_FACTORY}\n  -> 空/未知 key {key!r} 的异常里不得携带 Crypto 源: {exc!r}"
            )
            continue

        assert not _is_crypto_source(source), (
            f"{CONTRACT_FACTORY}\n  -> 非法跃迁：空/未知 key {key!r} 解析出 "
            f"{type(source).__module__}.{type(source).__name__}（name={getattr(source, 'name', '?')!r}）"
            f"= Crypto 源；用户会在 ETF 图上看到币价（04-chain L1-F ①）"
        )

    # 行内容层：绝不允许任何取数路径在空 market 下产出 Crypto 行。
    # 不发真网络（父层约束5）：fake_http 拦住一切出站请求，只允许硬失败路径返回空行集。
    from w1_contract import FakeResponse

    fake_http.enqueue(FakeResponse(500, {"error": "W1-red: 禁止真网络"}))
    try:
        rows = factory.get_kline("", "159776", "1D", 5)
    except Exception:
        rows = []
    assert not rows, (
        f"{CONTRACT_FACTORY}\n  -> 空 market 取数必须零行（硬失败），实得 {len(rows)} 行: {rows[:3]}"
    )
