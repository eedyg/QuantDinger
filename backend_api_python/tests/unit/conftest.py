"""W1 (eestock datasource) unit-test fixtures.

contract: 06-contract.md 全表（波 W1-red）
  本目录是 06 契约「红测名」列的落点。契约里的路径写的是 `tests/data_sources/...`、
  `tests/strategy_v2/...`、`tests/markets/...`；实际落点统一加 `unit/` 前缀
  （`tests/unit/data_sources/...` 等），目的是**避开仓库根 `tests/conftest.py`**——
  那个 conftest 在 session 级 `from app import create_app`，会拉起 app 并连生产库。
  W1 阶段一律零 DB、零真网络。契约路径 -> 实际路径见下表；测试函数名与契约逐字一致，不自创。

契约路径 -> 实际路径:
  tests/data_sources/test_eestock_source.py        -> tests/unit/data_sources/test_eestock_source.py
  tests/data_sources/test_factory_cnetf.py         -> tests/unit/data_sources/test_factory_cnetf.py
  tests/strategy_v2/test_instruments_cnetf.py      -> tests/unit/strategy_v2/test_instruments_cnetf.py
  tests/strategy_v2/test_cnetf_disclosure.py       -> tests/unit/strategy_v2/test_cnetf_disclosure.py
  tests/strategy_v2/test_upstream_zero_diff_guard.py -> tests/unit/strategy_v2/test_upstream_zero_diff_guard.py
  tests/markets/test_cnetf_visibility.py           -> tests/unit/markets/test_cnetf_visibility.py

运行方式（W1-red 探测出的唯一可行运行器，父层已批准 A 方案）:
    sudo -n docker cp backend_api_python/tests/unit/. quantdinger-backend:/tmp/w1/tests/unit/
    sudo -n docker exec -w /app quantdinger-backend \
      env PYTHONPATH=/tmp/w1/pylibs python -m pytest \
      /tmp/w1/tests/unit -q -p no:cacheprovider --no-header
  禁在 /app 产生 .pytest_cache（故强制 -p no:cacheprovider）。
"""

from __future__ import annotations

import os
import sys

# 让子目录测试文件能 `import w1_contract`（pytest 默认只把测试文件自身目录放进 sys.path）。
_UNIT_DIR = os.path.dirname(os.path.abspath(__file__))
if _UNIT_DIR not in sys.path:
    sys.path.insert(0, _UNIT_DIR)

import pytest  # noqa: E402

try:  # 容器运行器有 requests；主机运行器（F 守卫）可能没有，此时 fake_http 不会被用到
    import requests  # noqa: F401
except ImportError:  # pragma: no cover - host runner without requests installed
    requests = None  # type: ignore[assignment]

from w1_contract import FakeHTTP  # noqa: E402

# 环境默认值：只给 app 模块导入所需的最小变量，绝不读部署用 .env 文件。
_ENV_DEFAULTS = {
    "SECRET_KEY": "w1-unit-test-secret-key-32-bytes-min",
    "ADMIN_USER": "w1testadmin",
    "ADMIN_PASSWORD": "w1-test-password",
    "TQDM_DISABLE": "1",
    "CACHE_ENABLED": "false",
    "SKIP_STARTUP_HOOKS": "1",
    "QD_STRATEGY_RUNTIME_WORKER": "1",
    # 06 契约 `.env.example` 行列出的适配器变量名。base url 指向不可解析主机；
    # 真网络被 fake_http 全程拦截，即使实现漏走 HTTP 也打不到任何真实服务。
    "EESTOCK_BASE_URL": "http://eestock.invalid.invalid:9",
    "EESTOCK_TIMEOUT_SECS": "5",
    "EESTOCK_MAX_PAGES": "8",
    "EESTOCK_VOLUME_UNIT": "shares",
}


@pytest.fixture(autouse=True)
def w1_env_defaults(monkeypatch: pytest.MonkeyPatch) -> None:
    """Minimal env so app modules import; never reads the deployment .env."""
    for key, value in _ENV_DEFAULTS.items():
        monkeypatch.setenv(key, value)


@pytest.fixture
def fake_http(monkeypatch: pytest.MonkeyPatch) -> FakeHTTP:
    """Recording, fully-offline HTTP fake (父层硬约束5: 全 mock, 禁真网络).

    替换 ``requests.Session.request``——同时覆盖 ``requests.get(...)`` 与
    ``session.request(...)``，所以适配器无论用哪种调用方式都会被拦住并记录请求形状。
    """
    if requests is None:  # pragma: no cover - host runner has no HTTP surface
        pytest.skip("requests 不可用：本用例需要容器运行器的 HTTP 拦截")
    fake = FakeHTTP()
    monkeypatch.setattr(requests.Session, "request", fake.dispatch)
    return fake
