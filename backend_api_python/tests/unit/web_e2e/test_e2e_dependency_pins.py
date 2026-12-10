"""W5 特征化守卫（R115）：e2e 依赖必须钉成**精确版本**，复现命令必须在部署文档里。

契约 / 债账锚（逐字来源）:
  债账 R115（`02-quantdinger-deploy-contract.md:211`）原文:
    「e2e 依赖未锁定：`web/package-lock.json` 被仓库 `.gitignore` 忽略 ⇒ 新机器复现需
     非锁定 `npm install`。处置 = 债账（e2e 依赖锁定策略；**禁**把 `node_modules` 入库）」
  W5 派工单实现范围 R115：「`web/package.json` 把 `@playwright/test` 等 e2e 依赖钉成
     **精确版本**（无 `^`/`~`），并在 `deploy/fork-notes.md` 写复现命令（安装 + 跑 e2e +
     证据目录 env 注入）。**禁**把 `node_modules` 入库、禁改仓库 `.gitignore` 之外的忽略策略」

类型: **特征化/守卫**（钉住策略本身，防"下次顺手写个 ^"）。
  红相来源：`deploy/fork-notes.md` 尚无 e2e 复现命令段 ⇒ T3 先红；T1/T2/T4 钉既有事实。

判据:
  T1 `web/package.json` 的每个依赖值必须是精确 semver（禁 `^`/`~`/`>=`/`<=`/`>`/`<`/`*`/`x`/`latest`/
     空 range/`git`/`file`/`link`/URL）——"钉成精确版本"的逐字判据。
  T2 `@playwright/test` 必须存在且被钉；已安装版本必须 = 钉住版本（锁的效力实测，不是纸面）。
  T3 `deploy/fork-notes.md` 必须含 e2e 复现命令三要素：安装（`npm install`）、跑 e2e
     （`playwright test`）、证据目录 env 注入（`E2E_EVIDENCE_DIR`）+ 浏览器安装 + 口令 env 注入
     （禁把口令写进文档，只允许 env/凭据文件引用）。
  T4 仓库卫生：`node_modules` 与 `package-lock.json` 必须**未跟踪**（`.gitignore` 现策略不许改）。

运行: 主机（仓库根可见）
  ~/.local/bin/pytest tests/unit/web_e2e/test_e2e_dependency_pins.py -q -p no:cacheprovider --noconftest
容器 canonical 运行器只 bind-mount `backend_api_python` ⇒ 仓库根不可见 ⇒ 显式 skip
（skip 串自带「未运行」字样，交卷台账据此判定；W1 F 守卫同一判例）。
"""

from __future__ import annotations

import json
import re
import subprocess
from pathlib import Path

import pytest

CONTRACT_R115 = "债账 R115（02-quantdinger-deploy-contract.md:211）/ W5 派工单 R115"
SKIP_NO_REPO_ROOT = "未运行: 仓库根不可见（容器运行器只挂 backend_api_python），e2e 依赖面必须在主机跑"

#: 精确 semver（可带 build/prerelease），前缀范围一律禁止。
_EXACT_PIN = re.compile(r"^(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)"
                        r"(?:-[0-9A-Za-z.-]+)?(?:\+[0-9A-Za-z.-]+)?$")


def _repo_root() -> Path:
    """仓库根 = `backend_api_python` 的父目录；容器运行器里不存在 ⇒ 显式 skip。"""
    repo_root = Path(__file__).resolve().parents[3].parent
    if not (repo_root / "web" / "package.json").is_file():
        pytest.skip(SKIP_NO_REPO_ROOT)
    return repo_root


def _package_json() -> dict:
    return json.loads((_repo_root() / "web" / "package.json").read_text(encoding="utf-8"))


def _fork_notes_text() -> str:
    return (_repo_root() / "deploy" / "fork-notes.md").read_text(encoding="utf-8")


def test_e2e_dependencies_are_exact_pins() -> None:
    """T1：e2e 依赖表里每个值必须是精确版本（`^`/`~`/range 一律红）。"""
    pkg = _package_json()
    offenders: dict = {}
    for section in ("dependencies", "devDependencies"):
        for name, spec in (pkg.get(section) or {}).items():
            if not _EXACT_PIN.match(str(spec).strip()):
                offenders[f"{section}.{name}"] = spec
    assert not offenders, (
        f"{CONTRACT_R115}\n  -> e2e 依赖未钉成精确版本（R115 的复现债根因=非锁定安装）："
        f"实得 {offenders}（派工单逐字：「无 `^`/`~`」；`web/package-lock.json` 被 .gitignore 忽略，"
        f"精确 pin 是唯一的锁定通道）"
    )


def test_playwright_pin_is_installed_exactly() -> None:
    """T2：`@playwright/test` 必须被钉，且 node_modules 里的已安装版本逐字 = 钉住版本。"""
    pkg = _package_json()
    dev = pkg.get("devDependencies") or {}
    assert "@playwright/test" in dev, (
        f"{CONTRACT_R115}\n  -> `web/package.json` 缺 `@playwright/test` 依赖（e2e 面无法复现）"
    )
    pinned = str(dev["@playwright/test"]).strip()
    assert _EXACT_PIN.match(pinned), f"{CONTRACT_R115}\n  -> `@playwright/test` 必须精确钉，实得 {pinned!r}"

    installed = _repo_root() / "web" / "node_modules" / "@playwright" / "test" / "package.json"
    if not installed.is_file():
        pytest.skip(SKIP_NO_REPO_ROOT + " / node_modules 未安装（主机 `cd web && npm install` 后复跑）")
    installed_version = str(json.loads(installed.read_text(encoding="utf-8")).get("version") or "")
    assert installed_version == pinned, (
        f"{CONTRACT_R115}\n  -> 已安装版本与钉住版本不一致（精确 pin 的效力必须实测）："
        f"installed={installed_version!r} pinned={pinned!r}"
    )


def test_fork_notes_document_the_e2e_reproduction() -> None:
    """T3：复现命令三要素必须落 `deploy/fork-notes.md`（安装 / 跑 e2e / 证据目录 env 注入）。"""
    text = _fork_notes_text()
    required = {
        "npm 安装通道": "npm install",
        "精确钉声明": "--save-exact",
        "跑 e2e": "playwright test",
        "浏览器安装": "playwright install",
        "证据目录 env 注入": "E2E_EVIDENCE_DIR",
        "口令 env 注入（禁写死）": "QD_E2E_PASSWORD",
        "已钉版本逐字": "@playwright/test",
    }
    missing = [label for label, needle in required.items() if needle not in text]
    assert not missing, (
        f"{CONTRACT_R115}\n  -> `deploy/fork-notes.md` 缺 e2e 复现要素 {missing}；"
        f"派工单逐字：「在 `deploy/fork-notes.md` 写复现命令（安装 + 跑 e2e + 证据目录 env 注入）」"
    )
    assert "node_modules" not in _tracked_paths(), (
        f"{CONTRACT_R115}\n  -> `node_modules` 被跟踪入库（派工单/债账明令禁止）；git ls-files 命中 "
        f"{_tracked_paths()[:3]}"
    )


def test_repository_hygiene_ignores_stay_unchanged() -> None:
    """T4：`node_modules`/`package-lock.json` 必须未跟踪，`.gitignore` 两条策略逐字存活。"""
    root = _repo_root()
    ignore_lines = {
        line.strip()
        for line in (root / ".gitignore").read_text(encoding="utf-8").splitlines()
        if line.strip() and not line.strip().startswith("#")
    }
    assert "node_modules/" in ignore_lines, (
        f"{CONTRACT_R115}\n  -> `.gitignore` 的 `node_modules/` 策略必须存活（禁改忽略策略）"
    )
    assert "package-lock.json" in ignore_lines, (
        f"{CONTRACT_R115}\n  -> `.gitignore` 的 `package-lock.json` 策略必须存活（R115 的成因，"
        f"本波不改忽略策略，只用精确 pin + 文档复现）"
    )
    tracked = _tracked_paths()
    assert not tracked, f"{CONTRACT_R115}\n  -> 仓库跟踪了 node_modules 路径（禁入库）：{tracked[:5]}"


def _tracked_paths() -> list:
    proc = subprocess.run(
        ["git", "-C", str(_repo_root()), "ls-files", "--", "web/node_modules"],
        capture_output=True, text=True, check=False,
    )
    return [line for line in proc.stdout.splitlines() if line.strip()]
