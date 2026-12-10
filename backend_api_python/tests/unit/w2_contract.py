"""W2-red shared harness: contract anchors, eestock catalog mock, seed runner, isolated test DB.

contract: 06-contract.md 行5（新建 `scripts/sync_cnetf_symbols.py` 目录灌入）
          06-contract.md 行6（`docker-compose.local.yml` + 运行时门禁 `scripts/qd-check-runtime.sh`）
          06-contract.md 行9（真环境验收，本波只留门禁，不写 e2e）
债账:     R101（CN 目录治理债：`159776` 在库与仓库均 0 命中、CN 目录 `asset_class` 全为 seed 默认 'crypto'）
          R104（测试库纪律：需要 DB 的用例只连独立测试库 `qd_test_w1`，禁连生产库 `quantdinger`）
          R107（`159776.SZ` 后缀写法静默落 CNStock 车道）
          R109（`EESTOCK_BASE_URL` 未进运行时 env）

本模块只做三件事（不在测试文件里重复实现）：
1) 把契约条目写进失败信息（每条 FAILED 指回 06 契约某行 / 某条债账）。
2) eestock 目录端点的 loopback mock（父层铁律3：全 mock、零真网络，禁连 eestock/东财/腾讯）。
   注意：mock 走 127.0.0.1 回环，不是真网络；被测脚本因此可以跑自己的真实 HTTP 客户端代码路径。
3) R104 测试库 harness：`qd_test_w1` 自建自管（建库前确认无同名、跑完 DROP），并硬挡生产库名。

契约路径 -> 实际路径（与 tests/unit/conftest.py 的 W1 映射同一理由：避开仓库根
`tests/conftest.py` 的 session 级 `create_app`，那个 conftest 会连生产库）:
  06 行5 `tests/services/test_cnetf_seed.py::*`  -> tests/unit/catalog/test_cnetf_seed.py::*
  债账 R107 写法白名单                            -> tests/unit/markets/test_cnetf_writing_forms.py::*
  06 行6 门禁脚本                                 -> scripts/qd-check-runtime.sh（shell，非 pytest）
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple
from urllib.parse import parse_qs, urlparse

# --------------------------------------------------------------------------- #
# 契约条目常量（06 行号 / 债账编号 -> 本波用途）
# --------------------------------------------------------------------------- #

CONTRACT_SEED = (
    "contract 06 行5(新建 scripts/sync_cnetf_symbols.py) / 债账 R101: "
    "目录灌入只允许走脚本(禁路由内联写库)；写入行必须 market='CNETF'、"
    "asset_class 取 eestock `type` 映射值(禁硬编码常量绕过真源)、is_active=1"
)
CONTRACT_SEED_IDEMPOTENT = (
    "contract 06 行5 / 债账 R101: 同一脚本跑两次 ⇒ (market='CNETF', symbol='159776') 行数必须 = 1"
    "（禁重复插行；asset 行由 trg_market_symbols_asset 触发器生成，同样禁重复）"
)
CONTRACT_WRITING_FORMS = (
    "contract 06 行3(app/services/strategy_v2/instruments.py: infer_market) / 债账 R107: "
    "「哪些写法属 CNETF」必须是封闭白名单；白名单外（含 `.SH/.SZ` 后缀形式的 ETF 码）必须显式拒绝。"
    "判例依据 = R105「错市场的分析结论比显式报错危险」；R107 处置列原文=「W2 红测钉住封闭白名单，其余显式拒绝」。"
    "同一条款的状态机列只禁止一件事：改掉裸 6 位码的既有推断（=> 裸 159776 必须仍是 CNStock）"
)
CONTRACT_RUNTIME_GATE = (
    "contract 06 行6(docker-compose.local.yml: celery 补 TZ / backend 透传 SHOW_CN_STOCK) / "
    "债账 R100(env 透传断链) + R109(EESTOCK_BASE_URL 未进运行时 env): "
    "门禁脚本 scripts/qd-check-runtime.sh 必须断言 celery TZ、backend SHOW_CN_STOCK+可见性、"
    "CNETF registry 登记、backend EESTOCK_BASE_URL 可解析；判据一律以容器实测为准（禁以 .env 写了就当生效）"
)
CONTRACT_DB_DISCIPLINE = (
    "债账 R104(判例): 需要 DB 的用例只连独立测试库 qd_test_w1（建库前确认无同名、跑完 DROP），"
    "禁连生产库 quantdinger 跑测试"
)

# --------------------------------------------------------------------------- #
# eestock 目录端点线格式正源（只读取证，不改）
#   crates/web/src/lib.rs:32   .route("/api/symbols", get(rest::get_symbols))
#   crates/web/src/dto.rs:862  SymbolsQuery{with_stats}（**无 code 参数**）
#   crates/web/src/dto.rs:803  SymbolDto{code,name,type,interval_secs,settlement,enabled,...}
#                              `type` = ADR-019 D11-1 闭集 etf/lof/stock/保留位；null=未知
# 派工单写的是 `GET /api/instruments?code=159776`：该端点在 eestock 侧不存在（lib.rs 路由表内
# 无 /api/instruments）。按 R106「契约正源 > 派工单」，本 harness 以 06 行5 的 `/api/symbols`
# 为正源，同时接收 `/api/instruments` 形状，避免把「端点拼写漂移」误报成「实现缺失」。
# --------------------------------------------------------------------------- #

EESTOCK_CATALOG_PATHS = ("/api/symbols", "/api/instruments")

# eestock `type` -> QD `asset_class` 映射（期望值由**mock 响应的 type 字段**推导，禁写死标的常量）。
# 依据: 06 行4 `MarketModule(key="CNETF", asset_class="etf")`；
#       migrations/20260712_market_symbol_asset_classes.sql（CNStock/HKStock/USStock => 'equity'，
#       HK/US 的 ETF 行用 asset_class='etf'）。
EESTOCK_TYPE_TO_ASSET_CLASS = {
    "etf": "etf",
    "lof": "etf",
    "stock": "equity",
}

# 目录灌入脚本落点候选（06 行5 只写 `scripts/sync_cnetf_symbols.py`，仓库里有两个同名 `scripts/`：
# 仓库根 scripts/（qd.sh、sync_env.py 等运维脚本）与 backend_api_python/scripts/
# （sync_market_symbols.py、migrate_canonical_symbols.py 等**导入 app 包**的脚本，与本波脚本同类）。
# canonical 容器运行器只 bind-mount backend_api_python ⇒ 只有后者在容器内可见。
# 两个候选都接受，存在性 + 行为一律断言；拼写歧义已入「契约冲突台账」。
SEED_SCRIPT_BASENAME = "sync_cnetf_symbols.py"


class _Paths:
    unit_dir = Path(__file__).resolve().parent
    tests_dir = unit_dir.parent
    backend_root = tests_dir.parent            # backend_api_python（容器里 = /repo）
    repo_root = backend_root.parent            # 仓库根（容器里不可见）


def seed_script_candidates() -> List[Path]:
    return [
        _Paths.backend_root / "scripts" / SEED_SCRIPT_BASENAME,
        _Paths.repo_root / "scripts" / SEED_SCRIPT_BASENAME,
    ]


def contract_fail(contract: str, detail: str) -> None:
    """Raise AssertionError so pytest prints FAILED (not collection ERROR)."""
    raise AssertionError(f"{contract}\n  -> {detail}")


def locate_seed_script(contract: str) -> Path:
    """Resolve `sync_cnetf_symbols.py` (06 行5). Missing script = RED, by design."""
    candidates = seed_script_candidates()
    found = [path for path in candidates if path.is_file()]
    if found:
        return found[0]
    contract_fail(
        contract,
        "生产脚本尚不存在（W2-ops 未做）。查找路径: "
        + " | ".join(str(path) for path in candidates),
    )


# --------------------------------------------------------------------------- #
# eestock 目录端点 mock（loopback only，零真网络；父层铁律3）
# --------------------------------------------------------------------------- #

# 目录内容：159776 的 type 来自 eestock 线格式（etf）；510300 故意给 stock，
# 用来打「实现把 asset_class 写死成 'etf'」这条捷径（反硬编码探针）。
DEFAULT_CATALOG_ROWS: Tuple[Dict[str, Any], ...] = (
    {
        "code": "159776",
        "name": "银河创新成长ETF",
        "type": "etf",
        "interval_secs": 60,
        "settlement": "T1",
        "enabled": True,
        "latest": None,
        "favorite": False,
    },
    {
        "code": "510300",
        "name": "沪深300ETF(探针: eestock type=stock)",
        "type": "stock",
        "interval_secs": 60,
        "settlement": "T1",
        "enabled": True,
        "latest": None,
        "favorite": False,
    },
)


class EestockCatalogServer:
    """In-process eestock catalog stub on 127.0.0.1 (records request shape)."""

    def __init__(self, rows: Iterable[Dict[str, Any]] = DEFAULT_CATALOG_ROWS) -> None:
        self.rows = [dict(row) for row in rows]
        self.requests: List[Dict[str, str]] = []
        self._server: Optional[ThreadingHTTPServer] = None
        self._thread: Optional[threading.Thread] = None

    # -- lifecycle ---------------------------------------------------------- #
    def __enter__(self) -> "EestockCatalogServer":
        return self.start()

    def __exit__(self, *exc: Any) -> bool:
        self.stop()
        return False

    def start(self) -> "EestockCatalogServer":
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args: Any) -> None:  # silence stdlib logging
                return

            def do_GET(self) -> None:  # noqa: N802 - stdlib API
                parsed = urlparse(self.path)
                query = parse_qs(parsed.query)
                outer.requests.append(
                    {"method": "GET", "path": parsed.path, "query": self.path.split("?", 1)[1] if "?" in self.path else ""}
                )
                if parsed.path.rstrip("/") in EESTOCK_CATALOG_PATHS:
                    code = (query.get("code") or [""])[0]
                    payload: Any
                    if code:
                        payload = next((r for r in outer.rows if r["code"] == code), None)
                        if payload is None:
                            self._respond(404, {"error": "symbol not registered"})
                            return
                    else:
                        payload = outer.rows
                    self._respond(200, payload)
                    return
                self._respond(404, {"error": f"unmapped path {parsed.path}"})

            def _respond(self, status: int, payload: Any) -> None:
                body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
                self.send_response(status)
                self.send_header("Content-Type", "application/json; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

        self._server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self._thread = threading.Thread(target=self._server.serve_forever, daemon=True)
        self._thread.start()
        return self

    def stop(self) -> None:
        if self._server is not None:
            self._server.shutdown()
            self._server.server_close()
            self._server = None
        if self._thread is not None:
            self._thread.join(timeout=5)
            self._thread = None

    # -- helpers ------------------------------------------------------------ #
    @property
    def base_url(self) -> str:
        if self._server is None:
            raise RuntimeError("EestockCatalogServer 未启动")
        host, port = self._server.server_address[:2]
        return f"http://{host}:{port}"

    def row(self, code: str) -> Dict[str, Any]:
        return next(r for r in self.rows if r["code"] == code)

    def catalog_paths_hit(self) -> List[str]:
        return [
            call["path"]
            for call in self.requests
            if call["path"].rstrip("/") in EESTOCK_CATALOG_PATHS
        ]


def run_seed_script(
    script: Path,
    catalog: EestockCatalogServer,
    *,
    db: Optional["TestDatabase"] = None,
    env_extra: Optional[Dict[str, str]] = None,
    cwd: Optional[Path] = None,
    timeout: int = 120,
) -> subprocess.CompletedProcess:
    """Run the seed script as a real subprocess (real CLI + real HTTP client path).

    Env is fully synthetic: eestock -> loopback mock, DATABASE_URL -> R104 测试库,
    `QUANTDINGER_ENV_FILE=/dev/null` 阻断 app/__init__.py 读部署 .env（生产库防线之一）。
    """
    env = dict(os.environ)
    env.update(TEST_DB_ENV_DEFAULTS)
    env["EESTOCK_BASE_URL"] = catalog.base_url
    if db is not None:
        env["DATABASE_URL"] = db.dsn
    if env_extra:
        env.update(env_extra)
    _guard_subprocess_database(env)
    return subprocess.run(
        [sys.executable, str(script)],
        cwd=str(cwd or _Paths.backend_root),
        env=env,
        capture_output=True,
        text=True,
        timeout=timeout,
    )


def _guard_subprocess_database(env: Dict[str, str]) -> None:
    """R104 硬闸：seed 子进程只允许连 `qd_test_*` 库；缺 DSN 或指向生产库 ⇒ 直接失败。"""

    dsn = (env.get("DATABASE_URL") or "").strip()
    if not dsn:
        contract_fail(
            CONTRACT_DB_DISCIPLINE,
            "拒绝执行灌入脚本：子进程 env 未带 DATABASE_URL（缺库时禁跑，禁让脚本自己找生产库）",
        )
    dbname = (urlparse(dsn).path or "").lstrip("/")
    assert_test_database_name(dbname)


def tail(text: str, limit: int = 1200) -> str:
    text = (text or "").strip()
    return text if len(text) <= limit else "...\n" + text[-limit:]


# --------------------------------------------------------------------------- #
# R104 测试库 harness（独立测试库 qd_test_w1，自建自管，硬挡生产库）
# --------------------------------------------------------------------------- #

ENV_ADMIN_DSN = "QD_TEST_POSTGRES_DSN"      # 复用仓库既有约定（tests/test_password_postgres.py）
ENV_DB_NAME = "QD_TEST_DB_NAME"             # 缺省 qd_test_w1
DEFAULT_TEST_DB_NAME = "qd_test_w1"
PRODUCTION_DB_NAMES = frozenset({"quantdinger"})
TEST_DB_NAME_RE = re.compile(r"^qd_test_[a-z0-9_]{1,40}$")
SKIP_NO_DB = (
    "需 DB 的测试未运行: 未设置 QD_TEST_POSTGRES_DSN"
    "（R104 要求独立测试库 qd_test_w1，禁连生产库 quantdinger）"
)

# 脚本子进程的最小 env：绝不指向生产库；`/dev/null` 阻断 .env 读取。
TEST_DB_ENV_DEFAULTS: Dict[str, str] = {
    "SKIP_STARTUP_HOOKS": "1",
    "CACHE_ENABLED": "false",
    "QUANTDINGER_ENV_FILE": os.devnull,
    "DB_TYPE": "postgresql",
    "EESTOCK_TIMEOUT_SECS": "5",
    "EESTOCK_MAX_PAGES": "3",
    "EESTOCK_VOLUME_UNIT": "shares",
}

_DB_CACHE: Dict[str, Any] = {}


def dsn_with_database(dsn: str, dbname: str) -> str:
    """Swap the database component of a `postgresql://user:pw@host:port/db` DSN."""
    parsed = urlparse(dsn)
    if not parsed.scheme.startswith("postgres"):
        contract_fail(CONTRACT_DB_DISCIPLINE, f"DSN 必须是 postgres*:// 形态，实得 {dsn.split('@')[-1]!r}")
    from urllib.parse import urlunsplit

    return urlunsplit((parsed.scheme, parsed.netloc, f"/{dbname}", parsed.query, parsed.fragment))


def assert_test_database_name(dbname: str, contract: str = CONTRACT_DB_DISCIPLINE) -> str:
    """Guard: only a `qd_test_*` database may be created / dropped / written."""
    if dbname in PRODUCTION_DB_NAMES:
        contract_fail(contract, f"目标库名 {dbname!r} 是生产库（R104 明令禁连），用例立即失败")
    if not TEST_DB_NAME_RE.match(dbname):
        contract_fail(
            contract,
            f"目标库名 {dbname!r} 不匹配 ^qd_test_[a-z0-9_]+$（R104 独立测试库命名纪律），用例立即失败",
        )
    return dbname


class TestDatabase:
    """Thin psycopg2 wrapper used by the catalog tests (assertions read the DB directly)."""

    def __init__(self, dsn: str, dbname: str, created_by_run: bool) -> None:
        self.dsn = dsn
        self.dbname = dbname
        self.created_by_run = created_by_run

    def query(self, sql: str, args: Sequence[Any] = ()) -> List[Tuple[Any, ...]]:
        import psycopg2

        conn = psycopg2.connect(self.dsn, connect_timeout=5)
        try:
            with conn.cursor() as cur:
                cur.execute(sql, tuple(args))
                rows = cur.fetchall() if cur.description else []
            conn.commit()
            return list(rows)
        finally:
            conn.close()

    def scalar(self, sql: str, args: Sequence[Any] = ()) -> Any:
        rows = self.query(sql, args)
        return rows[0][0] if rows and rows[0] else None

    def symbol_rows(self, market: str, symbol: str) -> List[Dict[str, Any]]:
        rows = self.query(
            "SELECT market, symbol, asset_class, is_active, exchange, name "
            "FROM qd_market_symbols WHERE market = %s AND UPPER(symbol) = %s "
            "ORDER BY exchange, symbol",
            (market, symbol.upper()),
        )
        keys = ("market", "symbol", "asset_class", "is_active", "exchange", "name")
        return [dict(zip(keys, row)) for row in rows]

    def count_symbols(self, market: str, symbol: str) -> int:
        return int(
            self.scalar(
                "SELECT count(*) FROM qd_market_symbols WHERE market = %s AND UPPER(symbol) = %s",
                (market, symbol.upper()),
            )
            or 0
        )

    def reset(self) -> None:
        """Clean the catalog tables (test DB only; name-guarded at open time)."""
        _reset_catalog_tables(self)

    def count_assets(self, market: str, symbol: str) -> int:
        return int(
            self.scalar(
                "SELECT count(*) FROM qd_market_assets WHERE market = %s AND UPPER(symbol) = %s",
                (market, symbol.upper()),
            )
            or 0
        )

    def current_database(self) -> str:
        return str(self.scalar("SELECT current_database()"))


def open_test_database(request: Any, *, init_schema: bool = True) -> TestDatabase:
    """Create (once per session) + clean the isolated test DB; drop it at session end.

    Skips (with the explicit "需 DB 的测试未运行" marker) when the DSN env is absent.
    Called from the **test body** (never a fixture) so a missing production script is
    reported as FAILED before the DB gate can turn the case into a SKIP.
    """

    import psycopg2

    dsn = (os.getenv(ENV_ADMIN_DSN) or "").strip()
    if not dsn:
        import pytest

        pytest.skip(SKIP_NO_DB)

    dbname = assert_test_database_name((os.getenv(ENV_DB_NAME) or DEFAULT_TEST_DB_NAME).strip())
    admin_db = (urlparse(dsn).path or "/postgres").lstrip("/")
    if admin_db in PRODUCTION_DB_NAMES:
        contract_fail(
            CONTRACT_DB_DISCIPLINE,
            f"{ENV_ADMIN_DSN} 指向库名 {admin_db!r}（生产库）；管理连接只允许连 postgres 维护库",
        )

    cached = _DB_CACHE.get(dbname)
    if cached is None:
        admin = psycopg2.connect(dsn, connect_timeout=5)
        admin.autocommit = True
        try:
            with admin.cursor() as cur:
                cur.execute("SELECT 1 FROM pg_database WHERE datname = %s", (dbname,))
                exists = cur.fetchone() is not None
                created_by_run = False
                if not exists:
                    # R104: 建库前先确认无同名（上面的 SELECT 即确认），然后建库。
                    cur.execute(sql_identifier_create(dbname))
                    created_by_run = True
        finally:
            admin.close()

        test_dsn = dsn_with_database(dsn, dbname)
        db = TestDatabase(test_dsn, dbname, created_by_run)
        # 先登记 DROP（R104: 跑完 DROP）：即使建 schema 失败也不给宿主留残库
        request.session.addfinalizer(lambda: _drop_test_database(dsn, dbname))
        if init_schema:
            _ensure_catalog_schema(db)
        _DB_CACHE[dbname] = db

    db = _DB_CACHE[dbname]
    _reset_catalog_tables(db)
    return db


def sql_identifier_create(dbname: str):
    """Composed statement for `CREATE DATABASE "<dbname>"` (psycopg2 quotes the identifier)."""

    from psycopg2 import sql

    assert_test_database_name(dbname)
    return sql.SQL("CREATE DATABASE {}").format(sql.Identifier(dbname))


def sql_drop_with_force(dbname: str):
    """Composed statement for `DROP DATABASE "<dbname>" WITH (FORCE)` (R104: 跑完 DROP)."""

    from psycopg2 import sql

    assert_test_database_name(dbname)
    return sql.SQL("DROP DATABASE IF EXISTS {} WITH (FORCE)").format(sql.Identifier(dbname))


def _init_sql_path() -> Path:
    return _Paths.backend_root / "migrations" / "init.sql"


def _ensure_catalog_schema(db: TestDatabase) -> None:
    """Apply migrations/init.sql once (1.3s measured) so qd_market_symbols + triggers exist."""

    import psycopg2

    with psycopg2.connect(db.dsn, connect_timeout=5) as conn:
        conn.autocommit = True
        with conn.cursor() as cur:
            cur.execute(
                "SELECT 1 FROM information_schema.tables WHERE table_name = %s AND table_schema = 'public'",
                ("qd_market_symbols",),
            )
            has_symbols = cur.fetchone() is not None
            cur.execute(
                "SELECT count(*) FROM pg_trigger t JOIN pg_class c ON c.oid = t.tgrelid "
                "WHERE c.relname = 'qd_market_symbols' AND NOT t.tgisinternal"
            )
            trigger_count = int(cur.fetchone()[0] or 0)
    if has_symbols and trigger_count:
        return
    script = _init_sql_path()
    if not script.is_file():
        contract_fail(CONTRACT_DB_DISCIPLINE, f"找不到 {script}（无法为测试库建 schema）")
    with psycopg2.connect(db.dsn, connect_timeout=10) as conn:
        conn.autocommit = True
        with conn.cursor() as cur:
            cur.execute(script.read_text(encoding="utf-8"))


def _reset_catalog_tables(db: TestDatabase) -> None:
    """Give every case a clean catalog (test DB only; name-guarded above)."""

    import psycopg2

    with psycopg2.connect(db.dsn, connect_timeout=5) as conn:
        conn.autocommit = True
        with conn.cursor() as cur:
            cur.execute("TRUNCATE TABLE qd_market_symbols, qd_market_assets RESTART IDENTITY CASCADE")


def _drop_test_database(admin_dsn: str, dbname: str) -> None:
    """R104: 跑完 DROP。Only `qd_test_*` names survive this call."""

    assert_test_database_name(dbname)
    import psycopg2

    admin = psycopg2.connect(admin_dsn, connect_timeout=5)
    admin.autocommit = True
    try:
        with admin.cursor() as cur:
            cur.execute(sql_drop_with_force(dbname))
    finally:
        admin.close()
    _DB_CACHE.pop(dbname, None)


