"""Judge 校准系数估计器测试——RED→GREEN。"""
import pytest

from eval_meta.judge import estimate_calibration


def test_estimator_recovers_known_biases():
    """最小二乘估计器必须恢复注入的已知偏差。

    注入：position_bias=0.10, length_bias=0.05, self_bias=0.20, authority_bias=0.02。
    """
    n = 100
    raw, positions, lengths, self_flags, auth_flags = [], [], [], [], []
    rng = __import__("random").Random(42)
    for i in range(n):
        pos = i % 3
        length = rng.uniform(100, 1000)
        is_self = i % 4 == 0
        is_auth = i % 5 == 0
        # 已知真实偏差 + 噪声
        score = 5.0 + 0.10 * pos + 0.05 * (length / 1000) + 0.20 * int(is_self) + 0.02 * int(is_auth) + rng.gauss(0, 0.05)
        raw.append(score)
        positions.append(pos)
        lengths.append(length)
        self_flags.append(is_self)
        auth_flags.append(is_auth)

    cal = estimate_calibration(
        "judge-est", raw_scores=raw, positions=positions, lengths=lengths,
        self_flags=self_flags, authority_flags=auth_flags,
    )
    assert cal.calibrated
    # 系数恢复在 ±0.05 内（噪声 0.05，样本 100）
    assert cal.position_bias == pytest.approx(0.10, abs=0.05)
    assert cal.length_bias == pytest.approx(0.05, abs=0.05)
    assert cal.self_bias == pytest.approx(0.20, abs=0.05)
    assert cal.authority_bias == pytest.approx(0.02, abs=0.05)


def test_estimator_requires_min_samples():
    """样本量 < 30 不算已校准。"""
    cal = estimate_calibration(
        "judge-low", raw_scores=[5.0] * 10, positions=[0] * 10,
        lengths=[500.0] * 10, self_flags=[False] * 10, authority_flags=[False] * 10,
    )
    assert not cal.calibrated
    assert cal.n_calibration == 10


def test_estimator_zero_bias_when_clean():
    """无偏差的合成数据必须估计出接近零的系数。

    注意：四个因子都必须有变异，否则设计矩阵降秩——那不是「零偏差」而是「不可识别」，
    见 test_estimator_rank_deficient_is_not_assessed。
    """
    n = 60
    raw = [5.0 + 0.01 * (i % 7) for i in range(n)]
    positions = [i % 3 for i in range(n)]
    lengths = [300.0 + 50.0 * (i % 8) for i in range(n)]
    self_flags = [i % 4 == 0 for i in range(n)]
    auth_flags = [i % 5 == 0 for i in range(n)]
    cal = estimate_calibration(
        "judge-clean", raw_scores=raw, positions=positions, lengths=lengths,
        self_flags=self_flags, authority_flags=auth_flags,
    )
    assert cal.calibrated
    assert abs(cal.position_bias) < 0.02
    assert abs(cal.length_bias) < 0.02
    assert abs(cal.self_bias) < 0.02
    assert abs(cal.authority_bias) < 0.02


def test_estimator_rank_deficient_is_not_assessed():
    """降秩电池必须 NOT_ASSESSED：旧版会把最小范数解当估计。

    实测（2026-12-05，HEAD）：四因子全常数的 30 样本电池 rank=1/5，
    旧版返回 calibrated=True 且 length_bias=3.150（凭空造出的长度偏差），
    correct() 会照单从每个分数里扣 3.150 分。
    """
    cal = estimate_calibration(
        "judge-flat", raw_scores=[5.0, 6.0, 7.0] * 10,
        positions=[0] * 30, lengths=[100.0] * 30,
        self_flags=[False] * 30, authority_flags=[False] * 30,
    )
    assert not cal.calibrated
    assert cal.basis.startswith("rank_deficient")
    assert cal.length_bias == 0.0 and cal.position_bias == 0.0
    assert cal.n_calibration == 30
