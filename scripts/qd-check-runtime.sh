#!/usr/bin/env bash
# qd-check-runtime.sh — W2-ops 运行时门禁（**门禁脚本，非 pytest**）
#
# contract 锚:
#   06-contract.md 行6「docker-compose.local.yml | celery 服务补 `TZ=${TZ:-Asia/Shanghai}`；
#     backend `environment` 透传 `SHOW_CN_STOCK`/`ENABLED_MARKETS` |
#     状态机非法跃迁: 用 `.env` 写了就当生效 = 非法判据（禁）|
#     红测名: 门禁脚本 `scripts/qd-check-runtime.sh`（断言 celery 有 TZ、backend 有
#     `SHOW_CN_STOCK`、容器内 `is_market_visible('CNETF')=True`）| 派工单: W2-ops」
#   债账 R100（`SHOW_CN_STOCK` 未被任何 compose 透传进 backend 容器 ⇒ 容器内 CNStock 不可见）
#   债账 R109（`02-quantdinger-deploy-contract.md:205`：`EESTOCK_BASE_URL` 只存在于
#     `.env.example`，未进运行时 env）
#   取证 V2（celery worker 无 TZ ⇒ 同串 epoch 差 28800 s）与契约总则「可见性/时区判据
#   一律以容器实测为准」⇒ 本脚本**只测运行中容器**，不读 compose、不读 `.env`
#   （`.env` 禁读；compose 断言只能靠 shell 的降级项在 w2-red-report.md「契约冲突台账」上报）。
#
# 断言（每条一行 `PASS/FAIL <名> <实测值>`，末尾 SUMMARY 汇总；有 FAIL ⇒ 退出码 1）:
#   1 celery_tz_asia_shanghai[<容器名>]  celery 容器 env `TZ` 必须 = Asia/Shanghai，
#     且容器内实测本地时区偏移必须 = +08:00（禁只看 compose 声明）
#   2 backend_show_cn_stock_true         backend 容器 env 必须有 `SHOW_CN_STOCK=true`
#   3 backend_is_market_visible_cnstock  backend 容器内 `is_market_visible('CNStock')` 必须为真
#   4 cnetf_registry_visible             backend 容器内 CNETF 必须在 registry
#     （`MARKET_MODULES` + `list_market_keys()` + `market_visibility._KNOWN_MARKETS`）登记且可见
#     （06 行4 非法跃迁列：未登记 `_KNOWN_MARKETS` 却宣称可见 = 非法）
#   5 backend_eestock_base_url_resolvable backend 容器 env 内 `EESTOCK_BASE_URL` 必须存在且可解析
#     （http/https + 非空 host，R109）
#   6 cnetf_catalogue_taxonomy_matches_registry  W5 门禁升级（父层裁决 2）：目录行
#     `qd_market_symbols` 里 CNETF 的 taxonomy 三元组 `(asset_class, product_type, api_family)`
#     必须**逐字等于**注册表声明（契约 06 行4 = taxonomy 真源）。债账 R117 的病根 =
#     “目录写入口写字面量 + 搜索面默认兜底” ⇒ 本条把这类漂移变成可观测的 FAIL，以后
#     “注册表 vs 目录”不需要再仲裁。读 = 只读 SELECT（零写、零 DDL）；
#     exec 走 `--user 10001`（生产容器 exec 铁律）。
#
# 只读探测纪律（父层铁律3）: 只用 `docker inspect` 读 env、`docker exec ... python -c` 读运行时
# 事实；禁写 /app、禁 compose up/down/restart、禁 volume 操作、禁读 `.env`。
# 探针 A（market_visibility）用 importlib 按路径加载单文件，纯 stdlib，实测不产生 DB 连接；
# 探针 B（registry）会 import 烘焙代码的 app 包（app/__init__ 只导入 flask/logger，
# 实测探针前后 `pg_stat_activity` 连接数不变 = 不连库）。
#
# 覆盖运行器: 默认 `sudo -n docker`（本机宿主权限事实：.env 属主 10001，运维走 root 包装）。
# 可用 `QD_DOCKER_BIN=docker` 覆盖（已在 docker 组的环境）。

set -uo pipefail

readonly EXPECTED_TZ="${QD_EXPECTED_TZ:-Asia/Shanghai}"
readonly EXPECTED_TZ_OFFSET="${QD_EXPECTED_TZ_OFFSET:-8:00:00}"
readonly APP_DIR="${QD_APP_DIR:-/app}"
readonly BACKEND_CONTAINER="${QD_BACKEND_CONTAINER:-quantdinger-backend}"
readonly CELERY_CONTAINERS="${QD_CELERY_CONTAINERS:-quantdinger-celery-backtest-worker quantdinger-celery-beat}"
# 生产容器 exec 用户（铁律：生产容器 exec 必须 --user 10001；rootfs 只读 ⇒ 禁 docker cp）
readonly PROBE_USER="${QD_PROBE_USER:-10001}"

pass_n=0
fail_n=0

say() { printf '%s\n' "$*"; }
record_pass() { pass_n=$((pass_n + 1)); say "PASS $1 $2"; }
record_fail() { fail_n=$((fail_n + 1)); say "FAIL $1 $2"; }

# --------------------------------------------------------------------------- #
# docker 通道（只读）
# --------------------------------------------------------------------------- #
DOCKER=()
if [ -n "${QD_DOCKER_BIN:-}" ]; then
  # shellcheck disable=SC2206
  DOCKER=($QD_DOCKER_BIN)
elif docker ps >/dev/null 2>&1; then
  DOCKER=(docker)
elif sudo -n docker ps >/dev/null 2>&1; then
  DOCKER=(sudo -n docker)
else
  record_fail "docker_probe_available" "observed: 无可用 docker 通道（docker ps 与 sudo -n docker ps 均失败）expected: 只读探测可用"
  say "SUMMARY total=1 pass=0 fail=1"
  exit 2
fi

docker_cmd() { "${DOCKER[@]}" "$@"; }

container_running() {
  [ "$(docker_cmd inspect -f '{{.State.Running}}' "$1" 2>/dev/null || true)" = "true" ]
}

# 容器 env（inspect 读，不 exec、不落盘、不打印未断言的键）
container_env_line() {
  docker_cmd inspect -f '{{range .Config.Env}}{{println .}}{{end}}' "$1" 2>/dev/null \
    | grep -F "$2=" | head -1
}

env_value() {
  local line
  line="$(container_env_line "$1" "$2")"
  if [ -z "$line" ]; then printf '<absent>'; else printf '%s' "${line#*=}"; fi
}

exec_probe() {
  # $1=容器 $2=workdir(可空) $3=python 源码 $4=容器内用户(可空，例 10001)
  local container="$1" workdir="$2" source="$3" user="${4:-}"
  local args=(exec)
  if [ -n "$user" ]; then args+=(--user "$user"); fi
  if [ -n "$workdir" ]; then args+=(-w "$workdir"); fi
  if [ -n "${QD_APP_DIR:-}" ]; then args+=(-e "QD_APP_DIR=$QD_APP_DIR"); fi
  docker_cmd "${args[@]}" "$container" python -c "$source" 2>&1
}

# --------------------------------------------------------------------------- #
# 探针源码（纯 stdlib / 烘焙代码；零写操作）
# --------------------------------------------------------------------------- #
PROBE_TZ='import datetime, os, time
now = datetime.datetime.now().astimezone()
print("TZ_env=%s tzname=%s utc_offset=%s local_now=%s" % (os.environ.get("TZ", "<absent>"), time.tzname, now.utcoffset(), now.strftime("%Y-%m-%d %H:%M:%S %Z")))'

PROBE_VISIBILITY='import importlib.util, os
root = os.environ.get("QD_APP_DIR", "/app")
path = os.path.join(root, "app", "utils", "market_visibility.py")
spec = importlib.util.spec_from_file_location("qd_market_visibility", path)
mod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mod)
print("visible_cnstock=%s visible_cnetf=%s enabled_whitelist=%s hidden=%s" % (mod.is_market_visible("CNStock"), mod.is_market_visible("CNETF"), sorted(mod.enabled_markets_whitelist()) or "<unset>", sorted(mod.hidden_markets())))'

PROBE_REGISTRY='import app.markets.registry as reg
import app.utils.market_visibility as mv
print("in_market_modules=%s in_market_order=%s in_known_markets=%s visible=%s" % ("CNETF" in reg.MARKET_MODULES, "CNETF" in reg.list_market_keys(), "CNETF" in mv._KNOWN_MARKETS, mv.is_market_visible("CNETF")))'

PROBE_EESTOCK='import os
from urllib.parse import urlparse
value = os.environ.get("EESTOCK_BASE_URL", "")
parsed = urlparse(value)
valid = bool(parsed.scheme in ("http", "https") and parsed.netloc)
print("value=%s valid=%s" % (value or "<absent>", valid))'

# 目录写入口 vs 注册表（R117 门禁升级；只读 SELECT，零写零 DDL）
PROBE_CATALOGUE_TAXONOMY='
import app.markets.registry as reg
from app.utils.db import get_db_connection

market = "CNETF"
module = reg.MARKET_MODULES.get(market)
expected = tuple(
    str(getattr(module, field, "") or "").strip().lower()
    for field in ("asset_class", "product_type", "api_family")
)
with get_db_connection() as db:
    cur = db.cursor()
    cur.execute(
        "SELECT asset_class, product_type, api_family, count(*) AS n FROM qd_market_symbols"
        " WHERE market = ? AND is_active = 1 GROUP BY 1, 2, 3 ORDER BY 1, 2, 3",
        (market,),
    )
    rows = [dict(row) for row in (cur.fetchall() or [])]
    cur.close()
observed = [
    (
        str(row.get("asset_class") or "").lower(),
        str(row.get("product_type") or "").lower(),
        str(row.get("api_family") or "").lower(),
        int(row.get("n") or 0),
    )
    for row in rows
]
distinct = sorted({triplet[:3] for triplet in observed})
match = len(distinct) == 1 and distinct[0] == expected
print("expected=%s observed=%s taxonomy_match=%s" % (expected, observed, match))'

# --------------------------------------------------------------------------- #
# 断言 1: celery 容器 TZ
# --------------------------------------------------------------------------- #
check_celery_tz() {
  local container="$1" name="celery_tz_asia_shanghai[${1}]"
  if ! container_running "$container"; then
    record_fail "$name" "observed: container_not_found/running=false expected: TZ=$EXPECTED_TZ 且实测偏移 +$EXPECTED_TZ_OFFSET"
    return
  fi
  local env_tz probe observed
  env_tz="$(env_value "$container" TZ)"
  probe="$(exec_probe "$container" "" "$PROBE_TZ")"
  observed="env TZ=${env_tz} | ${probe}"
  if [ "$env_tz" = "$EXPECTED_TZ" ] && printf '%s' "$probe" | grep -q "utc_offset=${EXPECTED_TZ_OFFSET}"; then
    record_pass "$name" "$observed"
  else
    record_fail "$name" "$observed expected: env TZ=${EXPECTED_TZ} 且容器内实测 utc_offset=${EXPECTED_TZ_OFFSET}（取证 V2：celery 无 TZ ⇒ 同串 epoch 差 28800s）"
  fi
}

# --------------------------------------------------------------------------- #
# 断言 2/3: backend SHOW_CN_STOCK + 容器内可见性
# --------------------------------------------------------------------------- #
check_backend_show_cn_stock() {
  local name=backend_show_cn_stock_true
  if ! container_running "$BACKEND_CONTAINER"; then
    record_fail "$name" "observed: container_not_found/running=false expected: SHOW_CN_STOCK=true"
    return
  fi
  local value whitelist probe out
  value="$(env_value "$BACKEND_CONTAINER" SHOW_CN_STOCK)"
  whitelist="$(env_value "$BACKEND_CONTAINER" ENABLED_MARKETS)"
  probe="$(env_value "$BACKEND_CONTAINER" SHOW_HK_STOCK)"
  out="env SHOW_CN_STOCK=${value}"
  case "$(printf '%s' "$value" | tr '[:upper:]' '[:lower:]')" in
    true|1|yes|on)
      record_pass "$name" "$out (ENABLED_MARKETS=${whitelist})"
      ;;
    *)
      record_fail "$name" "$out expected: SHOW_CN_STOCK=true（06 行6 backend environment 透传；观测参考 ENABLED_MARKETS=${whitelist} SHOW_HK_STOCK=${probe}）"
      ;;
  esac
}

check_backend_cnstock_visible() {
  local name=backend_is_market_visible_cnstock
  if ! container_running "$BACKEND_CONTAINER"; then
    record_fail "$name" "observed: container_not_found/running=false expected: is_market_visible('CNStock')=True"
    return
  fi
  local probe
  probe="$(exec_probe "$BACKEND_CONTAINER" "$APP_DIR" "$PROBE_VISIBILITY")"
  if printf '%s' "$probe" | grep -q "visible_cnstock=True"; then
    record_pass "$name" "$probe"
  else
    record_fail "$name" "$probe expected: 容器内 is_market_visible('CNStock')=True（债账 R100 实测 False / hidden=['CNStock']）"
  fi
}

# --------------------------------------------------------------------------- #
# 断言 4: CNETF 在 registry 登记且可见
# --------------------------------------------------------------------------- #
check_cnetf_registry_visible() {
  local name=cnetf_registry_visible
  if ! container_running "$BACKEND_CONTAINER"; then
    record_fail "$name" "observed: container_not_found/running=false expected: CNETF 在 MARKET_MODULES/MARKET_ORDER/_KNOWN_MARKETS 登记且可见"
    return
  fi
  local probe
  probe="$(exec_probe "$BACKEND_CONTAINER" "$APP_DIR" "$PROBE_REGISTRY")"
  if printf '%s' "$probe" | grep -q "in_market_modules=True" \
     && printf '%s' "$probe" | grep -q "in_market_order=True" \
     && printf '%s' "$probe" | grep -q "in_known_markets=True" \
     && printf '%s' "$probe" | grep -q "visible=True"; then
    record_pass "$name" "$probe"
  else
    record_fail "$name" "$probe expected: in_market_modules/in_market_order/in_known_markets/visible 全 True（06 行4 非法跃迁列：未登记 _KNOWN_MARKETS 却宣称可见 = 非法）"
  fi
}

# --------------------------------------------------------------------------- #
# 断言 5: backend 容器 env 内 EESTOCK_BASE_URL 可解析（R109）
# --------------------------------------------------------------------------- #
check_backend_eestock_base_url() {
  local name=backend_eestock_base_url_resolvable
  if ! container_running "$BACKEND_CONTAINER"; then
    record_fail "$name" "observed: container_not_found/running=false expected: EESTOCK_BASE_URL 在 backend 容器 env 内存在且可解析"
    return
  fi
  local env_value probe
  env_value="$(env_value "$BACKEND_CONTAINER" EESTOCK_BASE_URL)"
  probe="$(exec_probe "$BACKEND_CONTAINER" "$APP_DIR" "$PROBE_EESTOCK")"
  if [ "$env_value" != "<absent>" ] && printf '%s' "$probe" | grep -q "valid=True"; then
    record_pass "$name" "env EESTOCK_BASE_URL=${env_value} | ${probe}"
  else
    record_fail "$name" "env EESTOCK_BASE_URL=${env_value} | ${probe} expected: 容器 env 内存在且解析为 http(s) + 非空 host（债账 R109：现仅存在于 .env.example）"
  fi
}

# --------------------------------------------------------------------------- #
# 断言 6: CNETF 目录行 taxonomy 三元组 == 注册表声明（R117 门禁升级）
# --------------------------------------------------------------------------- #
check_cnetf_catalogue_taxonomy() {
  local name=cnetf_catalogue_taxonomy_matches_registry
  if ! container_running "$BACKEND_CONTAINER"; then
    record_fail "$name" "observed: container_not_found/running=false expected: CNETF 目录行三元组 = 注册表声明"
    return
  fi
  local probe
  probe="$(exec_probe "$BACKEND_CONTAINER" "$APP_DIR" "$PROBE_CATALOGUE_TAXONOMY" "$PROBE_USER")"
  if printf '%s' "$probe" | grep -q "taxonomy_match=True"; then
    record_pass "$name" "$probe"
  else
    record_fail "$name" "$probe expected: taxonomy_match=True — 目录行的 (asset_class, product_type, api_family) 必须逐字等于 app.markets.registry 的 CNETF 声明（契约 06 行4 = 真源；债账 R117：目录写入口禁写字面量）"
  fi
}

# --------------------------------------------------------------------------- #
say "# qd-check-runtime.sh — contract 06 行6 / 债账 R100 + R109 + R117（判据 = 容器实测，禁以 .env 写了就当生效）"
say "# host=$(printf '%s' "$(hostname || echo unknown)")  utc_now=$(date -u '+%Y-%m-%dT%H:%M:%SZ')  docker='${DOCKER[*]}'"

for container in $CELERY_CONTAINERS; do
  check_celery_tz "$container"
done
check_backend_show_cn_stock
check_backend_cnstock_visible
check_cnetf_registry_visible
check_backend_eestock_base_url
check_cnetf_catalogue_taxonomy

total=$((pass_n + fail_n))
say "SUMMARY total=${total} pass=${pass_n} fail=${fail_n}"
if [ "$fail_n" -gt 0 ]; then
  exit 1
fi
exit 0
