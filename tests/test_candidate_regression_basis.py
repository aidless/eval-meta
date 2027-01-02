# P4 回归率的第二种计量口径：candidate 视角（row 级 candidate_regression_rate）。
#
# 动机（实测，2026-11-16）：三份真账本（evoagent trust-probe-01/02/03，共 96 行
# 252 笔 edit）在 edit 视角下 regression_rate 只落 0.0 与 1.0 两极——shared blame
# 使同一候选里"无辜"的 edit 也被记 regression，于是 REGRESSION_BLOCK_RATE 只在
# 0.0/1.0 两处翻转，判别力 NO_DISCRIMINATION。改用候选级回归率后，该阈值在
# (0.5, 0.7) 区间出现 L3→L2 翻转。本文件钉住这条口径的机械行为。
#
# 纪律（AGENTS.md 第 21 条）：每条断言两段——RED 注入违规必须判红，
# GREEN 合规输入必须放行该放行的。
from __future__ import annotations

from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]

from eval_meta.trust import score_history, score_kind  # noqa: E402


def _rows(n, *, kind="tool", verdict="effective_fix", precision=0.8,
          candidate_rate=None):
    """构造 n 行账本；candidate_rate 为 None 时该键完全缺席（模拟旧账本）。"""
    rows = []
    for i in range(n):
        row = {
            "run_id": f"r{i}", "candidate_id": f"c{i}", "valid": True,
            "prediction_precision": precision,
            "edits": [{"edit_id": "e1", "kind": kind, "verdict": verdict,
                       "prediction_precision": precision}],
        }
        if candidate_rate is not None:
            row["candidate_regression_rate"] = candidate_rate
        rows.append(row)
    return rows


def test_default_basis_is_edit_and_unchanged():
    # 守卫：不传 regression_basis 时行为与旧版逐字一致（编辑级计量）
    s = score_kind(_rows(8, verdict="regression"), "tool")
    assert s.regression_rate == 1.0
    assert s.level == "L3"


def test_candidate_basis_blocks_even_when_edits_look_clean():
    # RED→GREEN：编辑级零回归（会被判 L2/L1），但候选级回归率 0.7 → 必须 L3
    rows = _rows(8, verdict="effective_fix", candidate_rate=0.7)
    edit_view = score_kind(rows, "tool")
    cand_view = score_kind(rows, "tool", regression_basis="candidate")
    assert edit_view.regression_rate == 0.0          # 这份账本在编辑视角是干净的
    assert cand_view.regression_rate == pytest.approx(0.7)
    assert cand_view.level == "L3"
    assert "regression_rate_high" in cand_view.reasons


def test_missing_rate_rows_do_not_dilute_the_mean():
    # 假阳守卫（AGENTS.md 第 37 条）：把缺席的候选级率当成 0.0 参与平均，会
    # 把"1.0 的类"稀释成 22/32=0.6875 这种看似温和的数——这正是 2026-11-16
    # 一次临时复算犯过的错。这里钉住：缺席行不计入分母。
    rows = _rows(4, kind="tool", candidate_rate=1.0)      # 4 行有率
    rows += _rows(4, kind="tool")                          # 4 行无率（旧账本）
    for i, row in enumerate(rows[4:]):
        row["run_id"] = f"old{i}"
    s = score_kind(rows, "tool", regression_basis="candidate")
    assert s.regression_rate == pytest.approx(1.0)         # 不是 0.5
    assert s.n_edits == 8                                  # 但样本量照记
    assert "candidate_rates=4" in s.basis


def test_candidate_basis_reports_which_basis_was_used():
    # 可追溯：读数必须自报口径，否则 0.7 与 0.0 两个数无从分辨是谁算的
    s = score_kind(_rows(8, candidate_rate=0.7), "tool", regression_basis="candidate")
    assert "regression_basis=candidate" in s.basis


def test_candidate_basis_falls_back_when_key_absent():
    # 兼容旧账本：没有 candidate_regression_rate 时退编辑级 + 打标，不静默改口径
    rows = _rows(8, verdict="regression")            # 无 candidate_rate 键
    s = score_kind(rows, "tool", regression_basis="candidate")
    assert s.regression_rate == pytest.approx(1.0)
    assert s.level == "L3"
    assert "candidate_rate_missing" in s.reasons
    assert "regression_basis=edit(requested candidate)" in s.basis


def test_candidate_basis_only_counts_rows_carrying_the_kind():
    # 边界：候选级率是行级量，只应计入「确实含该类编辑」的行，
    # 否则别的 kind 的行会把本 kind 的回归率稀释。
    rows = _rows(6, kind="tool", candidate_rate=1.0)
    rows += _rows(6, kind="prompt", candidate_rate=0.0)
    for i, row in enumerate(rows[6:]):
        row["run_id"] = f"p{i}"
        row["edits"][0]["kind"] = "prompt"
    tool = score_kind(rows, "tool", regression_basis="candidate")
    prompt = score_kind(rows, "prompt", regression_basis="candidate")
    assert tool.regression_rate == pytest.approx(1.0)
    assert prompt.regression_rate == pytest.approx(0.0)
    assert tool.level == "L3"
    assert prompt.level == "L1"


def test_score_history_threads_the_basis():
    # 端到端：score_history 必须把口径透传到每一类，且阈值块自报口径
    rows = _rows(8, verdict="effective_fix", candidate_rate=0.9)
    edit_report = score_history(rows)
    cand_report = score_history(rows, regression_basis="candidate")
    assert edit_report["thresholds"]["regression_basis"] == "edit"
    assert cand_report["thresholds"]["regression_basis"] == "candidate"
    assert edit_report["verdict"] == "PASS"          # 编辑级零回归 + 高精度 → L1
    assert cand_report["verdict"] == "BLOCK"         # 候选级 0.9 → L3


def test_explicit_candidate_rate_coverage_fields():
    # item 3: 显式 coverage 字段（行覆盖）可直接消费，不靠解析 basis 文本
    rows = _rows(4, kind="tool", candidate_rate=1.0)
    rows += _rows(4, kind="tool")
    for i, row in enumerate(rows[4:]):
        row["run_id"] = f"old{i}"
    s = score_kind(rows, "tool", regression_basis="candidate")
    d = s.to_dict()
    assert d["candidate_rate_rows_covered"] == 4
    assert d["candidate_rows_with_kind"] == 8
    assert "candidate_rates=4/8" in d["basis"]

    # edit-basis rows 也应带字段（全覆盖或为 0 但语义一致）
    s2 = score_kind(_rows(6, kind="tool", candidate_rate=0.5), "tool", regression_basis="edit")
    d2 = s2.to_dict()
    assert d2["candidate_rate_rows_covered"] == 6
    assert d2["candidate_rows_with_kind"] == 6
    assert d2["n_edits"] == 6

    # score_history 透传到 kinds
    report = score_history(rows, regression_basis="candidate")
    kd = report["kinds"]["tool"]
    assert kd["candidate_rate_rows_covered"] == 4
    assert kd["candidate_rows_with_kind"] == 8
