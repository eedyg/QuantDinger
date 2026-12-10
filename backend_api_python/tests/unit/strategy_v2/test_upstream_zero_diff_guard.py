"""W1-red F: 上游零改动守卫（脚本式测试，允许绿；今天必须绿）。

contract: 06-contract.md 行3「上游 `equity.py:16` 与 `equity_data.py:90` 必须保持零 diff（脚本断言）」
contract: 04-chain L3-I1「上游回测面文件（equity.py、equity_data.py）必须与上游同 sha、零行改动」

为什么必须绿：这条守的是 fork 的**合并可持续性**——一旦有人改这两个上游文件，
每次同步上游都会背冲突，而且既有 CN 回测历史结果不可比（04-chain L3-F）。
红了就说明有人动了上游文件，属实现车道越界，不是测试问题。

运行器：本条需要 git 与 .git（容器 /app 是烘焙代码、无 .git、无 git 二进制），
因此**在主机跑**：
    cd backend_api_python && ~/.local/bin/pytest tests/unit/strategy_v2/test_upstream_zero_diff_guard.py -q -p no:cacheprovider
"""

from __future__ import annotations

import os
import subprocess
from pathlib import Path

import os
import sys

_UNIT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _UNIT_DIR not in sys.path:
    sys.path.insert(0, _UNIT_DIR)

from w1_contract import CONTRACT_ZERO_DIFF, contract_fail

# 06 契约行3 点名的两个上游文件（相对 backend_api_python）
UPSTREAM_OWNED_FILES = (
    "app/services/strategy_v2/equity.py",
    "app/services/strategy_v2/equity_data.py",
)
# 基线解析链：显式 env -> 契约字面 ref -> 本 fork 的 ff-only 上游镜像
BASELINE_CANDIDATES = ("upstream/main", "origin/main")


def _repo_root() -> Path:
    start = Path.cwd().resolve()
    for candidate in [start, *start.parents]:
        if (candidate / ".git").exists():
            return candidate
    contract_fail(
        CONTRACT_ZERO_DIFF,
        f"当前工作目录链上找不到 .git（cwd={start}）；"
        "本条必须在**主机仓库**里跑（容器 /app 无 .git，且禁 docker cp 改 /app）",
    )


def _resolve_baseline(repo: Path) -> str:
    override = (os.getenv("QD_UPSTREAM_REF") or "").strip()
    candidates = ([override] if override else []) + list(BASELINE_CANDIDATES)
    for ref in candidates:
        probe = subprocess.run(
            ["git", "-C", str(repo), "rev-parse", "--verify", "--quiet", ref],
            capture_output=True,
            text=True,
        )
        if probe.returncode == 0:
            return ref
    contract_fail(
        CONTRACT_ZERO_DIFF,
        f"找不到上游基线 ref，已尝试 {candidates}；"
        "需 `git fetch upstream`（属父层授权动作，测试车道不自行 fetch）",
    )


def test_equity_files_unchanged_vs_upstream() -> None:
    """`git diff --name-only <upstream> -- equity.py equity_data.py` 必须为空。"""
    repo = _repo_root()
    backend = repo / "backend_api_python"
    baseline = _resolve_baseline(repo)

    paths = [str(backend / rel) for rel in UPSTREAM_OWNED_FILES]
    for path in paths:
        if not Path(path).exists():
            contract_fail(CONTRACT_ZERO_DIFF, f"守卫目标文件不存在: {path}")

    diff = subprocess.run(
        ["git", "-C", str(repo), "diff", "--name-only", baseline, "--", *paths],
        capture_output=True,
        text=True,
    )
    assert diff.returncode == 0, (
        f"{CONTRACT_ZERO_DIFF}\n  -> git diff 执行失败 rc={diff.returncode}: {diff.stderr.strip()}"
    )
    changed = [line.strip() for line in diff.stdout.splitlines() if line.strip()]
    assert not changed, (
        f"{CONTRACT_ZERO_DIFF}\n  -> 上游文件出现改动（基线 {baseline}）：{changed}。"
        f"契约要求 {list(UPSTREAM_OWNED_FILES)} 零 diff（equity.py:16 EQUITY_MARKETS 与 "
        f"equity_data.py:90 raw 白名单只读不改）"
    )

    # 未跟踪/未提交改动也算越界（工作树脏 = 实现车道改了上游面）
    status = subprocess.run(
        ["git", "-C", str(repo), "status", "--porcelain", "--", *paths],
        capture_output=True,
        text=True,
    )
    dirty = [line.strip() for line in status.stdout.splitlines() if line.strip()]
    assert not dirty, (
        f"{CONTRACT_ZERO_DIFF}\n  -> 工作树对上游文件有未提交改动：{dirty}"
    )
