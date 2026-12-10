"""W2-red: R104 测试库纪律的自检（特征化用例，非 TDD 目标）。

contract 锚:
  债账 R104（`02-quantdinger-deploy-contract.md:199`）原文:
    「QD 的 `tests/conftest.py` session 级 `create_app` 会连生产库 ⇒ 单元波次（W1）一律零 DB + 全 mock；
     需要 DB 的目录/搜索测试（W2）必须用独立测试库（`qd_test_w1`，建库前确认无同名、跑完 DROP），
     **禁连生产库 `quantdinger` 跑测试**」
  06-contract.md 行5 的目录/搜索用例（`tests/unit/catalog/test_cnetf_seed.py`）就跑在这套 harness 上，
  所以 harness 本身必须先被钉住：连到的库必须是 `qd_test_w1`，schema 必须有 `qd_market_symbols`
  与 `trg_market_symbols_asset` 触发器（契约行5「asset 行由触发器生成」的前提）。

类型: **特征化**（钉 harness 前置条件，不改生产代码即可转绿）。
  - 库名护栏用例零 DB，canonical 运行器里就跑（恒绿）。
  - 两条真连库用例缺 `QD_TEST_POSTGRES_DSN` 时**显式 skip**，
    skip 原因串固定为 `需 DB 的测试未运行: ...`（交卷台账据此标「未运行」）。
"""

from __future__ import annotations

import os

import pytest

from w2_contract import (
    CONTRACT_DB_DISCIPLINE,
    DEFAULT_TEST_DB_NAME,
    ENV_DB_NAME,
    PRODUCTION_DB_NAMES,
    SKIP_NO_DB,
    assert_test_database_name,
    contract_fail,
    dsn_with_database,
    open_test_database,
)


def test_production_database_name_is_refused() -> None:
    """库名护栏：`quantdinger`（生产库）与任何非 `qd_test_*` 库名必须被拒（零 DB，恒可跑）。"""
    for name in sorted(PRODUCTION_DB_NAMES) + ["postgres", "template1", "quantdinger_test", "public"]:
        with pytest.raises(AssertionError) as exc:
            assert_test_database_name(name)
        if CONTRACT_DB_DISCIPLINE not in str(exc.value):
            contract_fail(CONTRACT_DB_DISCIPLINE, f"拒绝 {name!r} 的失败信息没有指回债账 R104: {exc.value}")
    for name in (DEFAULT_TEST_DB_NAME, "qd_test_w2"):
        if assert_test_database_name(name) != name:
            contract_fail(CONTRACT_DB_DISCIPLINE, f"{name!r} 应被接受为独立测试库名")


def test_dsn_rewrite_keeps_host_and_swaps_database() -> None:
    """harness 用 DSN 换库名时必须保留 host/端口/账号，只换库（禁换宿主=禁漂到生产实例）。"""
    dsn = "postgresql://qd_user:secret-pw@postgres:5432/postgres"
    moved = dsn_with_database(dsn, DEFAULT_TEST_DB_NAME)
    if "@postgres:5432/qd_test_w1" not in moved:
        contract_fail(
            CONTRACT_DB_DISCIPLINE,
            f"换库后的 DSN 必须保留宿主 postgres:5432 且库名替换为 qd_test_w1，实得 {moved!r}",
        )


def test_isolated_test_db_is_not_the_production_database(request) -> None:
    """真连一次：`current_database()` 必须 = `qd_test_w1`（R104 判据的直接复验）。"""
    db = open_test_database(request)
    if db.current_database() != db.dbname:
        contract_fail(
            CONTRACT_DB_DISCIPLINE,
            f"连接落在 {db.current_database()!r}，harness 期望 {db.dbname!r}",
        )
    if db.current_database() in PRODUCTION_DB_NAMES:
        contract_fail(CONTRACT_DB_DISCIPLINE, f"连到了生产库 {db.current_database()!r}")
    expected_name = (os.getenv(ENV_DB_NAME) or DEFAULT_TEST_DB_NAME).strip()
    if db.dbname != expected_name or not db.dbname.startswith("qd_test_"):
        contract_fail(
            CONTRACT_DB_DISCIPLINE,
            f"harness 必须连到独立测试库 {expected_name!r}（^qd_test_ 前缀），实得 {db.dbname!r}",
        )


def test_isolated_test_db_has_catalog_schema(request) -> None:
    """schema 前提：`qd_market_symbols` + `trg_market_symbols_asset`（契约行5「asset 行由触发器生成」）。"""
    db = open_test_database(request)
    tables = db.query(
        "SELECT table_name FROM information_schema.tables WHERE table_schema='public' "
        "AND table_name = ANY(%s)",
        (["qd_market_symbols", "qd_market_assets", "qd_market_sync_runs"],),
    )
    present = sorted(row[0] for row in tables)
    missing = sorted({"qd_market_symbols", "qd_market_assets"} - set(present))
    if missing:
        contract_fail(
            CONTRACT_DB_DISCIPLINE,
            f"测试库 {db.dbname!r} 缺目录表 {missing}（已存在: {present}）；harness 应能从 migrations/init.sql 建 schema",
        )
    triggers = db.query(
        "SELECT tgname FROM pg_trigger WHERE tgrelid='qd_market_symbols'::regclass AND NOT tgisinternal"
    )
    names = sorted(row[0] for row in triggers)
    if "trg_market_symbols_asset" not in names:
        contract_fail(
            CONTRACT_DB_DISCIPLINE,
            f"qd_market_symbols 必须挂 asset 触发器（06 行5），实得触发器: {names}",
        )


def test_skip_marker_is_explicit() -> None:
    """skip 串必须自带「需 DB 的测试未运行」字样（交卷台账据此判定，禁静默跳过）。"""
    if "需 DB 的测试未运行" not in SKIP_NO_DB or "qd_test_w1" not in SKIP_NO_DB:
        contract_fail(
            CONTRACT_DB_DISCIPLINE,
            f"缺库 skip 串必须显式标注未运行并点名独立测试库，实得 {SKIP_NO_DB!r}",
        )
