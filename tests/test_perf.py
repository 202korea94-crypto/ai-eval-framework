"""성능 평가 기둥 — 짝지은 비교, 묶음 부트스트랩, 기록장 규칙."""

import pytest

from aieval.perf.compare import Pair, paired, stability
from aieval.perf.ledger import EvalRerunError, Ledger, Run, fingerprint


def test_paired_counts_and_verdict():
    better = [Pair(str(i), str(i // 10), i % 10 < 5, i % 10 < 9) for i in range(400)]     # 50% → 90%
    r = paired(better)
    assert r["only_b"] == 160 and r["only_a"] == 0 and r["verdict"].startswith("좋아짐")
    same = [Pair(str(i), str(i), i % 2 == 0, i % 2 == 1) for i in range(40)]              # 50% vs 50%, 서로 엇갈림
    assert paired(same)["verdict"].startswith("우연")


def test_cluster_ci_is_wider_when_items_move_together():
    # 묶음 안의 칸들이 함께 맞고 틀림 → 칸 단위로 보면 과신
    pairs = [Pair(f"{c}-{i}", str(c), False, c % 3 != 0) for c in range(12) for i in range(30)]
    r = paired(pairs)
    w_cluster = r["ci_cluster"][1] - r["ci_cluster"][0]
    w_item = r["ci_item"][1] - r["ci_item"][0]
    assert w_cluster > 2 * w_item


def test_stability():
    s = stability([0.70, 0.74, 0.72])
    assert round(s["spread"], 2) == 0.04 and round(s["mean"], 2) == 0.72


def test_ledger_eval_once(tmp_path):
    led = Ledger(tmp_path / "runs.jsonl")
    run = lambda fp: Run("xbrl", "AI", "v3", "eval", {"acc": 0.8}, 10, fingerprint=fp)
    assert led.record(run("a")) == "기록함"
    assert led.record(run("a")) == "이미 같은 결과가 있음"         # 같은 결과 다시 → 그대로
    with pytest.raises(EvalRerunError):
        led.record(run("b"))                                        # 다른 결과로 다시 재기 → 막음
    with pytest.raises(ValueError):
        led.record(run("b"), allow_rerun=True)                      # 이유 없이 → 막음
    assert led.record(run("b"), allow_rerun=True, reason="버그 수정 후") == "기록함"
    assert led.runs()[-1]["rerun_reason"] == "버그 수정 후"
    assert led.record(Run("xbrl", "AI", "v3", "dev", {}, 1, fingerprint="c")) == "기록함"
    assert led.record(Run("xbrl", "AI", "v3", "dev", {}, 1, fingerprint="d")) == "기록함"   # 개발용은 몇 번이든
