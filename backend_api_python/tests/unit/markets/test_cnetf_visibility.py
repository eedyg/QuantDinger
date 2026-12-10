"""W1-red D: CNETF 可见性 + 就绪态登记红测。

contract: 06-contract.md 行4「app/markets/registry.py + app/utils/market_visibility.py」
  `MarketModule(key="CNETF", asset_class="etf", features=["research","backtest","paper"], ...)`
  + `MARKET_ORDER` + `_KNOWN_MARKETS` 登记；
  状态机非法跃迁列：「未登记 `_KNOWN_MARKETS` 却宣称可见 = 非法跃迁（禁）」。
contract: 04-chain L1-T「登记必须齐全五处」；取证 V5「`SHOW_CN_STOCK` 未透传（实测 visible=False）」

本文件用显式 env 映射（不读部署 .env）驱动 registry 的纯函数，零 DB、零网络。
"""

from __future__ import annotations

from typing import Any, Dict

import pytest

import os
import sys

_UNIT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _UNIT_DIR not in sys.path:
    sys.path.insert(0, _UNIT_DIR)

from w1_contract import CONTRACT_VISIBILITY, contract_fail

CNETF_FEATURES = {"research", "backtest", "paper"}
EESTOCK_SETTING_KEYS = {"EESTOCK_BASE_URL", "EESTOCK_TIMEOUT_SECS", "EESTOCK_MAX_PAGES", "EESTOCK_VOLUME_UNIT"}


def _registry() -> Dict[str, Any]:
    from app.markets import registry

    return {
        "MARKET_MODULES": registry.MARKET_MODULES,
        "MARKET_ORDER": registry.MARKET_ORDER,
        "list_market_keys": registry.list_market_keys,
        "serialize_market_module": registry.serialize_market_module,
        "registry": registry,
    }


def _cnetf_module(reg: Dict[str, Any]) -> Any:
    module = reg["MARKET_MODULES"].get("CNETF")
    if module is None:
        contract_fail(
            CONTRACT_VISIBILITY,
            "registry.MARKET_MODULES 缺 'CNETF' 的 MarketModule（06 行4 要求 "
            'key="CNETF", asset_class="etf", features=["research","backtest","paper"]）；'
            f"已登记: {sorted(reg['MARKET_MODULES'])}",
        )
    return module


# ---------------------------------------------------------------------------
# contract 06 行4: 开关置位时 CNETF 必须可见，且登记三处齐全
# ---------------------------------------------------------------------------
def test_cnetf_visible_when_flag_set(monkeypatch: pytest.MonkeyPatch) -> None:
    """ENABLED_MARKETS 含 CNETF ⇒ 可见；并且 MARKET_MODULES / MARKET_ORDER / _KNOWN_MARKETS 必须已登记。"""
    from app.utils import market_visibility

    monkeypatch.setenv("ENABLED_MARKETS", "Crypto,CNETF")

    reg = _registry()
    module = _cnetf_module(reg)

    assert market_visibility.is_market_visible("CNETF") is True, (
        f"{CONTRACT_VISIBILITY}\n  -> ENABLED_MARKETS='Crypto,CNETF' 时 is_market_visible('CNETF') "
        f"必须 True，实得 False"
    )
    # 可见性白名单正源（06 行4 明列 _KNOWN_MARKETS；未登记却宣称可见 = 非法跃迁）
    assert "CNETF" in set(market_visibility._KNOWN_MARKETS), (
        f"{CONTRACT_VISIBILITY}\n  -> market_visibility._KNOWN_MARKETS 必须含 'CNETF'，"
        f"实得 {sorted(market_visibility._KNOWN_MARKETS)}（未登记却可见 = 非法跃迁）"
    )
    assert "CNETF" in reg["MARKET_ORDER"], (
        f"{CONTRACT_VISIBILITY}\n  -> registry.MARKET_ORDER 必须含 'CNETF'，实得 {reg['MARKET_ORDER']}"
    )
    assert "CNETF" in reg["list_market_keys"](), (
        f"{CONTRACT_VISIBILITY}\n  -> list_market_keys() 必须含 'CNETF'，实得 {reg['list_market_keys']()}"
    )
    # 模块字段口径（06 行4 逐字）
    assert module.key == "CNETF", f"{CONTRACT_VISIBILITY}\n  -> key 必须是 'CNETF'，实得 {module.key!r}"
    assert module.asset_class == "etf", (
        f"{CONTRACT_VISIBILITY}\n  -> asset_class 必须是 'etf'（成本口径由标的类型决定，04-chain L4-I1），"
        f"实得 {module.asset_class!r}"
    )
    assert set(module.features) == CNETF_FEATURES, (
        f"{CONTRACT_VISIBILITY}\n  -> features 必须是 {sorted(CNETF_FEATURES)}，实得 {list(module.features)}"
    )
    assert "live" not in set(module.features), (
        f"{CONTRACT_VISIBILITY}\n  -> CNETF 禁 live 交易面（本波只 research/backtest/paper），"
        f"实得 features={list(module.features)}"
    )


# ---------------------------------------------------------------------------
# contract 06 行4: required 依赖缺失时必须报 blocked（不得伪装成 ready）
# ---------------------------------------------------------------------------
def test_cnetf_blocked_status_when_required_missing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """EESTOCK_BASE_URL 未配置 ⇒ CNETF 模块 status 必须是 'blocked'，且开关置位时仍可见。"""
    monkeypatch.setenv("ENABLED_MARKETS", "Crypto,CNETF")
    # 契约要求「required 依赖缺失 ⇒ blocked」，因此必须显式造出「未配置」环境。
    for key in EESTOCK_SETTING_KEYS:
        monkeypatch.delenv(key, raising=False)

    reg = _registry()
    module = _cnetf_module(reg)
    env: Dict[str, str] = {"ENABLED_MARKETS": "Crypto,CNETF"}

    payload: Dict[str, Any] = reg["serialize_market_module"](module, env)

    assert payload["key"] == "CNETF", f"{CONTRACT_VISIBILITY}\n  -> 序列化 key 必须 CNETF，实得 {payload.get('key')!r}"
    assert payload["asset_class"] == "etf", (
        f"{CONTRACT_VISIBILITY}\n  -> 序列化 asset_class 必须 etf，实得 {payload.get('asset_class')!r}"
    )
    required = [d for d in payload["data_sources"] if d.get("required")]
    if not required:
        contract_fail(
            CONTRACT_VISIBILITY,
            "CNETF 模块必须声明 required 数据依赖（eestock 基址/超时），否则「依赖缺失」永远判不出来；"
            f"实得 data_sources={[d.get('key') for d in payload['data_sources']]}",
        )
    assert any(
        EESTOCK_SETTING_KEYS & set(d.get("setting_keys") or []) for d in required
    ), (
        f"{CONTRACT_VISIBILITY}\n  -> required 依赖的 setting_keys 必须含 06 行 `.env.example` 列出的 "
        f"{sorted(EESTOCK_SETTING_KEYS)} 之一，实得 "
        f"{[d.get('setting_keys') for d in required]}"
    )
    assert payload["status"] == "blocked", (
        f"{CONTRACT_VISIBILITY}\n  -> 未配置 EESTOCK_BASE_URL 时 status 必须 'blocked'"
        f"（registry._status_for 的 required 未 configured 分支），实得 {payload['status']!r}"
    )
    assert payload["enabled"] is True, (
        f"{CONTRACT_VISIBILITY}\n  -> ENABLED_MARKETS 含 CNETF 时 enabled 必须 True，实得 {payload['enabled']!r}"
    )
