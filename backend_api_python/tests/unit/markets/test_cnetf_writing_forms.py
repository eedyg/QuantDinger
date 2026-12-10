"""W2-red: CNETF 写法封闭白名单（关闭债账 R107）。

contract 锚:
  06-contract.md 行3「`app/services/strategy_v2/instruments.py` | `_MARKETS` 增 `"cnetf": "CNETF"`；
    `infer_market` 增 ETF 前缀规则（`15/16/5x`）；`:107` 六位默认推断保持不动 |
    状态机非法跃迁: 把裸 6 位码的既有推断改掉 = 非法跃迁（禁）」
  债账 R107（`02-quantdinger-deploy-contract.md:203`）原文:
    「`159776.SZ` 后缀写法会静默落进 CNStock 车道：`infer_market` 的 CNETF 规则位于上游后缀规则
     （`.SH/.SZ -> CNStock`）与裸 6 位规则之后 ⇒ 只有 `SZ159776` 前缀形式进 CNETF。
     风险：策略串写 `159776.SZ` 时拿不到 eestock 真值且无报错。
     处置 = 债账（W2 红测钉住「哪些写法属 CNETF」的封闭白名单，其余显式拒绝；
     关闭前禁止把后缀形式写进策略标的串）」

本波对「显式拒绝」的契约解释（写死一种，禁实现二选一蒙混）:
  解释 = **抛 `InstrumentParseError`**（与 `parse_instrument` 既有拒绝面同型：
  `strategyV2.marketUnknown:*` / `strategyV2.instrumentRequired` 都是这一型）。
  依据链: 06 行3 状态机列只禁止「改掉裸 6 位码推断」，未禁止对 ETF 前缀 + `.SH/.SZ`
  后缀组合显式报错；R107 处置列要求「其余显式拒绝」；判例 R105 给出裁决尺度
  「错市场的分析结论比显式报错危险」。⇒ 静默落 CNStock 车道 = 契约禁止的形态。
  唯一放宽处 = `CNETF:` 显式前缀 + 后缀 body（`CNETF:159776.SZ`）：允许「显式报错」
  **或**「归一成裸 6 位码」，两者都是可判定信号；禁止把带后缀的串原样交给 eestock
  （eestock 只认 6 位码，`crates/web/src/dto.rs` KlineQuery.code ⇒ 原样透传 = 静默 404）。

类型: **TDD 目标**（白名单内的正例是 W1 已交付的**特征化**用例，本条整体预期 = FAILED，
唯一价值点 = `159776.SZ` 现在会静默落 CNStock 车道）。
"""

from __future__ import annotations

from typing import Any, Dict, List, Tuple

from w2_contract import CONTRACT_WRITING_FORMS, contract_fail

# 期望形态标记（闭集）
CNETF = "CNETF"                 # 白名单：必须解析成 CNETF
CNSTOCK = "CNStock"             # 上游既有推断：不许动（06 行3 非法跃迁列）
REJECT = "REJECT"               # 白名单外：必须显式抛 InstrumentParseError
CNETF_DECIDABLE = "CNETF_DECIDABLE"  # 显式报错 或 归一成裸 6 位码；禁原样透传后缀

# 封闭白名单：白名单内的写法 → CNETF；白名单外的 ETF 码写法 → 显式拒绝。
CLOSED_SET: Tuple[Tuple[str, str], ...] = (
    # ---- 白名单正例（W1 已交付 = 特征化，钉住不许漂移）----
    ("CNETF:159776", CNETF),          # 显式市场前缀（契约 06 行3 主形式）
    ("cnetf:159776", CNETF),          # 前缀大小写不敏感（`_MARKETS` 键是小写）
    ("SZ159776", CNETF),              # 交易所前缀形式（R107 明列：只有这种前缀形式进 CNETF）
    ("SH510300", CNETF),              # 5x 段 → SH，同一白名单
    # ---- 上游既有推断（禁改；06 行3 状态机非法跃迁列）----
    ("159776", CNSTOCK),              # 裸 6 位码：现状 CNStock，本波不许改
    ("510300", CNSTOCK),              # 同上（5x 段裸码也保持上游行为）
    ("000001.SZ", CNSTOCK),           # 非 ETF 段的 `.SZ` 后缀：必须保持 CNStock（拒绝规则的作用域探针）
    ("600000.SH", CNSTOCK),           # 非 ETF 段的 `.SH` 后缀：同上
    # ---- 白名单外：R107 要求显式拒绝（本条就是关闭 R107 的红）----
    ("159776.SZ", REJECT),            # 债账 R107 的原始风险写法
    ("510300.SH", REJECT),            # 5x 段同罪
    ("160105.SZ", REJECT),            # 16 段（LOF）同罪：钉住拒绝规则覆盖整个 ETF 前缀集
    ("SZ159776.SZ", REJECT),          # 前缀 + 后缀混写：白名单外
    # ---- 显式前缀 + 后缀 body：允许报错或归一，禁止原样透传（见模块 docstring）----
    ("CNETF:159776.SZ", CNETF_DECIDABLE),
)

# 封闭性探针：这些写法必须**不是** CNETF（白名单是封闭集，不许随手扩）。
NOT_CNETF_FORMS: Tuple[str, ...] = (
    "159776",            # 裸码 = 上游 CNStock
    "159776@SH",         # 带 @ 交易所后缀：`_normalize_symbol` 剥 '@' 之后落裸码规则
    "ETF:159776",        # 自造市场别名
    "CNStock:159776.SZ",  # 显式 CNStock + 后缀：不许被改写成 CNETF
)


def _outcome(parse_instrument: Any, form: str) -> Dict[str, str]:
    try:
        spec = parse_instrument(form)
    except Exception as exc:  # 只接受显式拒绝这一型
        return {"kind": "raise", "type": type(exc).__name__, "detail": str(exc)}
    return {
        "kind": "parsed",
        "market": str(getattr(spec, "market", "") or ""),
        "symbol": str(getattr(spec, "symbol", "") or ""),
        "detail": f"market={getattr(spec, 'market', '')!r} symbol={getattr(spec, 'symbol', '')!r}",
    }


def test_cnetf_writing_forms_closed_set() -> None:
    """`parse_instrument` 的 CNETF 写法集合必须是封闭白名单；白名单外显式拒绝（关闭 R107）。"""
    from app.services.strategy_v2.instruments import (
        InstrumentParseError,
        parse_instrument,
    )

    violations: List[str] = []

    for form, expectation in CLOSED_SET:
        got = _outcome(parse_instrument, form)

        if expectation in (CNETF, CNSTOCK):
            if got["kind"] != "parsed":
                violations.append(
                    f"{form!r} 期望解析成 {expectation!r}，实得显式抛错 "
                    f"{got['type']}: {got['detail']}"
                )
            elif got["market"] != expectation:
                violations.append(
                    f"{form!r} 期望 market={expectation!r}，实得 {got['detail']}"
                )
            elif expectation == CNETF and got["symbol"] == "":
                violations.append(f"{form!r} 解析成 CNETF 后 symbol 为空: {got['detail']}")
            continue

        if expectation == REJECT:
            if got["kind"] != "raise":
                violations.append(
                    f"{form!r} 必须**显式拒绝**（R107 处置列「其余显式拒绝」+ 判例 R105），"
                    f"实得静默解析: {got['detail']}"
                )
            elif got["type"] != "InstrumentParseError":
                violations.append(
                    f"{form!r} 显式拒绝必须落在 `InstrumentParseError`（parse_instrument 既有拒绝面），"
                    f"实得 {got['type']}: {got['detail']}"
                )
            continue

        # CNETF_DECIDABLE：报错可接受；解析成功则必须归一成裸 6 位码（禁把后缀交给 eestock）
        if got["kind"] == "raise":
            if got["type"] != "InstrumentParseError":
                violations.append(
                    f"{form!r} 的显式拒绝必须落在 `InstrumentParseError`，实得 {got['type']}: {got['detail']}"
                )
            continue
        if got["market"] != CNETF:
            violations.append(f"{form!r} 显式 CNETF 前缀必须落 CNETF 或显式报错，实得 {got['detail']}")
        elif got["symbol"] != "159776":
            violations.append(
                f"{form!r} 解析成 CNETF 后 symbol 必须归一为裸 6 位码 '159776'"
                f"（eestock KlineQuery.code 只认 6 位码，带后缀透传 = 静默 404），实得 {got['detail']}"
            )

    for form in NOT_CNETF_FORMS:
        got = _outcome(parse_instrument, form)
        if got["kind"] == "parsed" and got["market"] == CNETF:
            violations.append(
                f"{form!r} 不在 CNETF 封闭白名单内，却解析成 CNETF（白名单必须封闭）: {got['detail']}"
            )

    if violations:
        contract_fail(
            CONTRACT_WRITING_FORMS,
            "写法封闭白名单被破坏，共 "
            f"{len(violations)} 条:\n  - " + "\n  - ".join(violations),
        )
