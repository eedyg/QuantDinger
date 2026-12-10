"""W2-red: CNETF 目录灌入脚本 `sync_cnetf_symbols.py` 的红测。

contract 锚:
  06-contract.md 行5「新建 `scripts/sync_cnetf_symbols.py` | 从 eestock `GET /api/symbols` 灌
    `qd_market_symbols`（market='CNETF'、asset_class 取 eestock `type`、is_active=1；
    asset 行由触发器生成）| 状态机非法跃迁: 在路由内联写库 = 治理禁止 | 红测名:
    `tests/services/test_cnetf_seed.py::test_159776_row_active_with_asset_class_etf`、
    `::test_search_finds_159776_after_seed` | 派工单: W2-ops」
  债账 R101（`159776` 在库与仓库均 0 命中；CN 目录 `asset_class` 全为 seed 默认 `'crypto'`）
  债账 R104（需要 DB 的用例只连独立测试库 `qd_test_w1`；禁连生产库 `quantdinger`）

用例名（逐字照抄派工单，落点 `tests/unit/catalog/`，路径映射理由见 tests/unit/conftest.py）:
  - test_159776_row_active_with_asset_class
  - test_seed_is_idempotent_no_duplicate_rows
派工单用例名与 06 行5 原名的差异（按 R106 记录，不静默改判据）:
  06 行5 原名 `test_159776_row_active_with_asset_class_etf` 带 `_etf` 后缀；派工单去掉了后缀，
  并明文要求「asset_class 必须等于 eestock `/api/instruments?code=159776` 返回的 `type` 映射值
  （**禁硬编码 'etf' 绕过真源**）」。本文件按派工单用例名落名，判据强度不降：期望值由
  **mock 响应里的 `type` 字段 + 映射表**推导，并额外加「把同一标的的 `type` 换成 stock 再跑一次」
  的反硬编码探针；eestock 侧不存在 `/api/instruments` 端点（见 w2_contract.py 取证块）。

类型: **TDD 目标**（W2-ops 实现后转绿）。当前预期 = FAILED（生产脚本不存在）。
运行（无 DB env 时两条用例先红在「脚本不存在」，再红/跳在 DB 门禁）:
    sudo -n docker run --rm -v "$PWD/backend_api_python:/repo" -w /repo \\
      quantdinger-backend-dev:local python -m pytest tests/unit -q -p no:cacheprovider --no-header
带 DB（R104 独立测试库）:
    sudo -n docker run --rm --network quantdinger_quantdinger-network \\
      -v "$PWD/backend_api_python:/repo" -w /repo quantdinger-backend-dev:local \\
      env QD_TEST_POSTGRES_DSN=postgresql://quantdinger:<pw>@postgres:5432/postgres \\
      python -m pytest tests/unit/catalog -q -p no:cacheprovider --no-header
"""

from __future__ import annotations

import pytest

from w2_contract import (
    CONTRACT_SEED,
    CONTRACT_SEED_IDEMPOTENT,
    DEFAULT_CATALOG_ROWS,
    EESTOCK_TYPE_TO_ASSET_CLASS,
    EestockCatalogServer,
    contract_fail,
    locate_seed_script,
    open_test_database,
    run_seed_script,
    tail,
)

MARKET = "CNETF"
CODE = "159776"
PROBE_CODE = "510300"


def _require_success(proc, contract: str) -> None:
    if proc.returncode != 0:
        contract_fail(
            contract,
            f"脚本非零退出（exit={proc.returncode}）。stderr 尾部:\n{tail(proc.stderr)}\nstdout 尾部:\n{tail(proc.stdout)}",
        )


def test_159776_row_active_with_asset_class(request) -> None:
    """`sync_cnetf_symbols.py` 必须把 159776 写进 qd_market_symbols，asset_class 来自 eestock `type`。

    判据（06 行5 + R101）:
      1. 脚本存在且可跑（exit=0）。
      2. 脚本必须**通过 eestock 目录端点取数**（mock 记录到 GET /api/symbols 或 /api/instruments），
         证明 asset_class 不是本地常量。
      3. 库内 (market='CNETF', symbol='159776') 恰好 1 行。
      4. `asset_class == 映射(mock 响应的 type)`（期望值由真源字段推导，测试内不写死 'etf' 常量）。
      5. `is_active` 为真。
      6. 反硬编码探针：同一标的的 eestock `type` 换成 `stock` 再跑一次，落库 asset_class
         必须跟着变成该 type 的映射值（写死 `'etf'` 的实现必被这条打死）。
    """
    script = locate_seed_script(CONTRACT_SEED)

    with EestockCatalogServer(DEFAULT_CATALOG_ROWS) as catalog:
        db = open_test_database(request)  # R104: 独立测试库；缺 env 则显式 skip

        proc = run_seed_script(script, catalog, db=db)
        _require_success(proc, CONTRACT_SEED)

        if not catalog.catalog_paths_hit():
            contract_fail(
                CONTRACT_SEED,
                "脚本没有向 eestock 目录端点发过任何请求（asset_class 不可能取自真源）。"
                f"mock 记录到的请求: {catalog.requests}",
            )

        source_type = str(catalog.row(CODE)["type"])
        expected_asset_class = EESTOCK_TYPE_TO_ASSET_CLASS[source_type]

        rows = db.symbol_rows(MARKET, CODE)
        if len(rows) != 1:
            contract_fail(
                CONTRACT_SEED,
                f"(market='{MARKET}', symbol='{CODE}') 必须恰好 1 行，实得 {len(rows)} 行: {rows}",
            )
        row = rows[0]
        if str(row["asset_class"]) != expected_asset_class:
            contract_fail(
                CONTRACT_SEED,
                f"asset_class 必须 = eestock type={source_type!r} 的映射值 {expected_asset_class!r}"
                f"（映射表见 w2_contract.EESTOCK_TYPE_TO_ASSET_CLASS），实得 {row['asset_class']!r}",
            )
        if not int(row["is_active"] or 0):
            contract_fail(CONTRACT_SEED, f"is_active 必须为真（06 行5 is_active=1），实得 {row['is_active']!r}")

        # 反硬编码探针（禁硬编码 'etf' 绕过真源）
        db.reset()
        with EestockCatalogServer([{**DEFAULT_CATALOG_ROWS[0], "type": "stock"}]) as probe_catalog:
            probe_proc = run_seed_script(script, probe_catalog, db=db)
            _require_success(probe_proc, CONTRACT_SEED)
            probe_rows = db.symbol_rows(MARKET, CODE)
            if len(probe_rows) != 1:
                contract_fail(
                    CONTRACT_SEED,
                    "反硬编码探针：eestock type='stock' 时也必须落 1 行，实得 "
                    f"{len(probe_rows)} 行: {probe_rows}",
                )
            probe_expected = EESTOCK_TYPE_TO_ASSET_CLASS["stock"]
            probe_actual = str(probe_rows[0]["asset_class"])
            if probe_actual == expected_asset_class and probe_expected != expected_asset_class:
                contract_fail(
                    CONTRACT_SEED,
                    f"asset_class 写死成 {probe_actual!r}：eestock 返回 type='stock' 时它没有跟着真源变化"
                    f"（期望 {probe_expected!r}）",
                )
            if probe_actual != probe_expected:
                contract_fail(
                    CONTRACT_SEED,
                    f"eestock type='stock' 时 asset_class 必须是映射值 {probe_expected!r}，实得 {probe_actual!r}",
                )


def test_seed_is_idempotent_no_duplicate_rows(request) -> None:
    """同一脚本跑两次 ⇒ 159776 行数 = 1（06 行5 / R101：禁重复插行；asset 行由触发器生成，同样禁重复）。"""
    script = locate_seed_script(CONTRACT_SEED_IDEMPOTENT)

    with EestockCatalogServer(DEFAULT_CATALOG_ROWS) as catalog:
        db = open_test_database(request)  # R104

        first = run_seed_script(script, catalog, db=db)
        _require_success(first, CONTRACT_SEED_IDEMPOTENT)
        first_count = db.count_symbols(MARKET, CODE)

        second = run_seed_script(script, catalog, db=db)
        _require_success(second, CONTRACT_SEED_IDEMPOTENT)
        second_count = db.count_symbols(MARKET, CODE)

        if first_count != 1:
            contract_fail(
                CONTRACT_SEED_IDEMPOTENT,
                f"第一次跑完 (CNETF,'{CODE}') 应为 1 行，实得 {first_count} 行（幂等断言以第二次为准，先记录基线）",
            )
        if second_count != 1:
            contract_fail(
                CONTRACT_SEED_IDEMPOTENT,
                f"第二次跑完 (CNETF,'{CODE}') 行数必须 = 1（禁重复插行），实得 {second_count} 行；"
                f"实得行: {db.symbol_rows(MARKET, CODE)}",
            )
        if db.count_assets(MARKET, CODE) > 1:
            contract_fail(
                CONTRACT_SEED_IDEMPOTENT,
                f"asset 行由 trg_market_symbols_asset 触发器生成，两次跑完 (CNETF,'{CODE}') 的 "
                f"qd_market_assets 行数必须 ≤ 1，实得 {db.count_assets(MARKET, CODE)} 行",
            )
