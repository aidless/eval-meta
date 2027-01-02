"""Judge 校准层（位置/长度/自我偏差校正 + 抗偏好泄漏门）——蓝图 §4.2。

锚定证据：
- 2026 Crossref：位置 flip 0.17–0.50、冗长 0.15–0.42、自我高估 +3.5~4.5、自信但错 0.075。
- PLOS One 10 周波次：校准提高与人类一致（τ=0.59–0.68 且降波动）。
- Preference Leakage (arXiv:2502.01534)：judge 偏好与自己同族模型，比既有偏差更难检测。

设计：judge 不是「可信」，是**可校准**。
1. 预注册校准电池估计位置/长度/自我/权威系数。
2. 修正模型：s_corrected = s − coefficient。
3. 抗偏好泄漏门：judge 与生成器同族时，必须判红（分数不可信）。

校准电池必须预注册（主指标唯一），否则本身成为被优化的目标（P6 自指问题）。
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Sequence



@dataclass(frozen=True)
class JudgeCalibration:
    """一个 judge 的校准系数（从预注册校准电池估计）。"""

    judge: str
    position_bias: float = 0.0     # 位置偏差（展示顺序偏好）
    length_bias: float = 0.0       # 长度偏差（冗长偏好）
    self_bias: float = 0.0         # 自我高估（judge 对自己族模型）
    authority_bias: float = 0.0    # 权威偏差（对知名模型）
    n_calibration: int = 0         # 校准样本量
    tau: float = 0.0               # 校准后与人类一致度（Kendall tau）
    calibrated: bool = False       # 是否已校准（n_calibration 足够 且 设计矩阵满秩）
    basis: str = ""               # 校准依据/拒绝原因（insufficient_samples / rank_deficient(k/5)）

    @property
    def total_bias(self) -> float:
        return self.position_bias + self.length_bias + self.self_bias + self.authority_bias


@dataclass(frozen=True)
class ScoredResponse:
    """一次带元数据的评分。"""

    response_id: str
    judge: str
    model: str
    raw_score: float            # judge 原始分（0-10 或 0-1）
    position: int = 0           # 展示位置（0=先）
    length_chars: int = 0       # 响应长度（字符）
    is_self_family: bool = False  # 是否 judge 与 model 同族
    is_authority: bool = False    # 是否知名模型


@dataclass(frozen=True)
class CorrectedScore:
    """校正后得分。"""

    response_id: str
    judge: str
    model: str
    raw_score: float
    corrected_score: float
    preference_leakage: bool     # 同族偏好判红
    basis: str

    def to_dict(self) -> dict:
        return {
            "response_id": self.response_id,
            "judge": self.judge,
            "model": self.model,
            "raw_score": round(self.raw_score, 4),
            "corrected_score": round(self.corrected_score, 4),
            "preference_leakage": self.preference_leakage,
            "basis": self.basis,
        }


# 本地拒绝门槛，不是论文给出的截止值。低于此 tau 的调用方记录直接拒绝。
TAU_FLOOR = 0.50
MIN_CALIBRATION_N = 30


@dataclass(frozen=True)
class JudgeCertification:
    """对一份 judge 记录的处置。

    本包没有「认证通过」这一档：certified 恒为 False。
    status 只可能是 REFUSED（记录本身不够）或 UNVERIFIED（没有独立重算）。
    """

    status: str
    reason: str
    certified: bool = False

    def __post_init__(self) -> None:
        if self.certified:
            raise ValueError("certify_judge never certifies a judge")
        if self.status not in {"REFUSED", "UNVERIFIED"}:
            raise ValueError(f"unknown certification status: {self.status}")


def certify_judge(
    calibration: JudgeCalibration | None,
    scores: Sequence[ScoredResponse],
    *,
    source: str,
) -> JudgeCertification:
    """决定能否把这份记录说成「judge 过关」。

    source:
    - ``scripted``：流水线演示里写死的系数。不是测量。
    - ``caller_supplied``：调用方给的校准记录。tau 与同族标记都不在这里重算。

    没有 ``measured`` 来源。本仓库没有人类标注电池，不能独立认证好 judge，
    也不能把高 tau 的调用方文件升级成 PASS。
    """
    if source not in {"scripted", "caller_supplied"}:
        return JudgeCertification("REFUSED", "unknown_source")
    if source == "scripted":
        return JudgeCertification("UNVERIFIED", "scripted_demo")
    if (
        calibration is None
        or not calibration.calibrated
        or calibration.n_calibration < MIN_CALIBRATION_N
    ):
        return JudgeCertification("REFUSED", "uncalibrated")
    if any(s.is_self_family for s in scores):
        return JudgeCertification("REFUSED", "preference_leakage")
    if calibration.tau < TAU_FLOOR:
        return JudgeCertification("REFUSED", "tau_below_floor")
    return JudgeCertification("UNVERIFIED", "caller_supplied_calibration")


def correct(scores: Sequence[ScoredResponse], calibrations: Sequence[JudgeCalibration]) -> list[CorrectedScore]:
    """应用校准 + 抗偏好泄漏门。

    修正模型（蓝图 §4.2）：s_corrected = s_raw − (position_bias + length_bias + self_bias + authority_bias)。
    偏好泄漏：judge 与 model 同族 → 必须判红，分数不可信。

    注：位置/长度/自我/权威偏差各自独立估计后，从原始分中扣除。
    若 judge 未校准（n_calibration < 30），校正不生效，但偏好泄漏仍判红。
    """
    calib_map = {c.judge: c for c in calibrations}
    results: list[CorrectedScore] = []
    for s in scores:
        cal = calib_map.get(s.judge)
        if cal is None or not cal.calibrated:
            # 未校准：只做偏好泄漏判红，不做偏差校正
            leakage = s.is_self_family
            basis = "uncalibrated"
            if leakage:
                basis = "uncalibrated,preference_leakage"
            results.append(CorrectedScore(
                response_id=s.response_id, judge=s.judge, model=s.model,
                raw_score=s.raw_score, corrected_score=s.raw_score,
                preference_leakage=leakage, basis=basis,
            ))
            continue

        # 已校准：扣除偏差（各系数夹紧到 ≥0，避免负偏差反向放大分数）
        deduction = (max(0.0, cal.position_bias) + max(0.0, cal.length_bias)
                     + max(0.0, cal.self_bias) + max(0.0, cal.authority_bias))
        corrected = max(0.0, s.raw_score - deduction)
        leakage = s.is_self_family
        basis = f"calibrated,deduct={deduction:.4f}"
        if leakage:
            basis += ",preference_leakage"
        results.append(CorrectedScore(
            response_id=s.response_id, judge=s.judge, model=s.model,
            raw_score=s.raw_score, corrected_score=corrected,
            preference_leakage=leakage, basis=basis,
        ))
    return results


def estimate_calibration(
    judge: str,
    raw_scores: Sequence[float],
    positions: Sequence[int],
    lengths: Sequence[float],
    self_flags: Sequence[bool],
    authority_flags: Sequence[bool],
    tau: float = 0.0,
    min_samples: int = 30,
) -> JudgeCalibration:
    """从预注册校准电池估计偏差系数。

    最小二乘拟合：raw ≈ intercept + β_pos·position + β_len·length_norm
                             + β_self·self_flag + β_auth·authority_flag
    其中 length_norm 是归一化长度（0-1，除以最大长度）。
    返回校准系数（position/length/self/authority 即 β_pos/β_len/β_self/β_auth）。

    校准电池必须预注册（主指标唯一），否则本身成为被优化的目标。
    样本量 < min_samples 不算已校准。
    """
    import numpy as np  # 只在真正拟合时才付 numpy 的 import 成本（~120ms）

    n = len(raw_scores)
    if n < min_samples:
        return JudgeCalibration(judge=judge, n_calibration=n, tau=tau, calibrated=False,
                                basis="insufficient_samples")

    # 归一化长度
    max_len = max(lengths) if lengths else 1.0
    len_norm = [l / max_len for l in lengths]

    # 设计矩阵：截距 + position + len_norm + self + authority
    X = np.column_stack([
        np.ones(n),
        np.array(positions, dtype=float),
        np.array(len_norm, dtype=float),
        np.array(self_flags, dtype=float),
        np.array(authority_flags, dtype=float),
    ])
    y = np.array(raw_scores, dtype=float)

    # 秩检查（必须满秩 5 = 截距 + 四个偏差项）：
    # 设计矩阵降秩时 lstsq 返回最小范数解，系数是「数值产物」不是估计。
    # 实测（2026-12-05）：position/length/self/authority 全常数的电池，rank=1/5，
    # 旧版输出 calibrated=True 且 length_bias=3.150 —— 一个凭空造出来的「长度偏差」，
    # correct() 会照单扣分。这里返回 NOT_ASSESSED，不产出系数。
    rank = int(np.linalg.matrix_rank(X))
    if rank < X.shape[1]:
        return JudgeCalibration(judge=judge, n_calibration=n, tau=tau, calibrated=False,
                                basis=f"rank_deficient({rank}/{X.shape[1]})")

    # 最小二乘（无正则化，简单线性）
    coef, *_ = np.linalg.lstsq(X, y, rcond=None)
    intercept, beta_pos, beta_len, beta_self, beta_auth = coef

    return JudgeCalibration(
        judge=judge,
        position_bias=float(beta_pos),
        length_bias=float(beta_len),
        self_bias=float(beta_self),
        authority_bias=float(beta_auth),
        n_calibration=n,
        tau=tau,
        calibrated=True,
        basis=f"lstsq rank={rank}/{X.shape[1]}",
    )


def _run_selftest() -> int:
    """RED→GREEN 自检。"""
    failures = 0
    cal = JudgeCalibration(
        judge="judge-A", position_bias=0.10, length_bias=0.05,
        self_bias=0.20, authority_bias=0.02, n_calibration=100, tau=0.62, calibrated=True,
    )

    # GREEN 1：已校准，扣减正常生效（无偏好泄漏）
    s = ScoredResponse(response_id="r1", judge="judge-A", model="m", raw_score=8.0,
                       position=0, length_chars=500, is_self_family=False)
    r = correct([s], [cal])[0]
    # corrected = 8.0 - (0.10+0.05+0.20+0.02) = 7.63
    if r.preference_leakage or abs(r.corrected_score - 7.63) > 1e-9:
        print(f"[FAIL] GREEN1: corrected should be 7.63, got {r.corrected_score:.4f} leakage={r.preference_leakage}")
        failures += 1
    else:
        print(f"[PASS] GREEN1: corrected={r.corrected_score:.4f}")

    # RED 1：同族偏好必须判红
    s = ScoredResponse(response_id="r2", judge="judge-A", model="m-same-family",
                       raw_score=8.5, is_self_family=True)
    r = correct([s], [cal])[0]
    if not r.preference_leakage:
        print("[FAIL] RED1: self-family should be flagged as preference leakage")
        failures += 1
    else:
        print("[PASS] RED1: self-family flagged")

    # RED 2：未校准 judge 不做偏差校正，但仍判偏好泄漏
    s = ScoredResponse(response_id="r3", judge="judge-B", model="m-same-family",
                       raw_score=8.0, is_self_family=True)
    r = correct([s], [cal])[0]
    if not r.preference_leakage:
        print("[FAIL] RED2: uncalibrated judge should still flag self-family")
        failures += 1
    else:
        print("[PASS] RED2: uncalibrated judge flags self-family")

    # RED 3：降秩电池（四个偏差因子全无变异）必须 NOT_ASSESSED，不得产出系数
    flat = estimate_calibration(
        "judge-flat", raw_scores=[5.0, 6.0, 7.0] * 10, positions=[0] * 30,
        lengths=[100.0] * 30, self_flags=[False] * 30, authority_flags=[False] * 30,
    )
    if flat.calibrated or flat.length_bias != 0.0:
        print(f"[FAIL] RED3: 降秩电池应 NOT_ASSESSED，实得 calibrated={flat.calibrated} length_bias={flat.length_bias:.3f}")
        failures += 1
    else:
        print(f"[PASS] RED3: 降秩电池 NOT_ASSESSED（{flat.basis}），未造出系数")

    # RED 3：高分、未标同族、tau 很低 → 必须拒绝，不得认证
    bad = JudgeCalibration(
        judge="judge-bad", n_calibration=100, tau=0.05, calibrated=True,
    )
    cert = certify_judge(
        bad,
        [ScoredResponse(response_id="r4", judge="judge-bad", model="m", raw_score=9.8)],
        source="caller_supplied",
    )
    if cert.certified or cert.status != "REFUSED" or cert.reason != "tau_below_floor":
        print(f"[FAIL] RED3: low-tau judge must be REFUSED, got {cert}")
        failures += 1
    else:
        print("[PASS] RED3: low-tau judge refused")

    print(f"\njudge 校准层 selftest: {'PASS' if failures == 0 else f'FAIL ({failures})'}")
    return failures


if __name__ == "__main__":
    import sys
    sys.exit(_run_selftest())
