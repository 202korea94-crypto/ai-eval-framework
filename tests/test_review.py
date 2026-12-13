"""검토 모듈 — 채점 규칙, 사례 스냅샷(답이 새지 않나), 저장본으로 결과 재현."""

import json
from pathlib import Path

from factory.review.bench import hit, load_bench
from factory.review.reviewer import numbered

BENCH = Path(__file__).resolve().parents[1] / "benchmarks" / "xbrl"


def test_hit_rule():
    gold = [{"file": "a.py", "line": 30}]
    assert hit([{"file": "a.py", "line": 33, "severity": "high"}], gold)
    assert not hit([{"file": "a.py", "line": 34, "severity": "high"}], gold)
    assert not hit([{"file": "a.py", "line": 30, "severity": "low"}], gold)
    assert hit([{"file": "a.py", "line": 30, "severity": "low"}], gold, 3, ("high", "medium", "low"))
    assert not hit([{"file": "b.py", "line": 30, "severity": "high"}], gold)


def test_numbered_lines():
    assert numbered({"x.py": "a\nb"}).splitlines() == ["===== x.py =====", "   1 | a", "   2 | b"]


def test_xbrl_cases_snapshot():
    meta, cases = load_bench(BENCH)
    assert meta["tolerance"] == 3 and meta["context"]
    assert sum(c["kind"] == "bug" for c in cases) == 5 and sum(c["kind"] == "clean" for c in cases) == 3
    for c in cases:
        code = "\n".join(c["files"].values())
        for h in ("E21", "E20", "첫 버전", "400자", "자르기 버그"):
            assert h not in code, (c["id"], h)
        for g in c["gold"]:
            assert 1 <= g["line"] <= len(c["files"][g["file"]].splitlines())


def test_v1_message_unchanged_and_v2_adds_counts():
    """v1(코드만) 메시지는 F1 그대로여야 저장본이 맞물린다. v2 는 줄별 횟수·출력을 붙인다."""
    from factory.review.reviewer import user_message
    files = {"x.py": "for a in b:\n    continue\n"}
    assert user_message(files, "ctx") == "[프로젝트] ctx\n\n[검토할 코드]\n===== x.py =====\n   1 | for a in b:\n   2 |     continue"
    ev = {"counts": {"x.py": {"1": 5, "2": 4}}, "runs": [{"cmd": "m", "returncode": 0, "stdout_tail": "끝"}]}
    m = user_message(files, "ctx", ev)
    assert "4회 |     continue" in m and "[실행 출력 끝부분]" in m and "끝" in m


def test_jet_cases_snapshot():
    meta, cases = load_bench(BENCH.parent / "jet")
    assert meta["context"] and sum(c["kind"] == "bug" for c in cases) == 7 and sum(c["kind"] == "clean" for c in cases) == 6
    for c in cases:
        code = "\n".join(c["files"].values())
        assert "공백으로 지우면" not in code, c["id"]          # 이력 주석이 남으면 답을 알려 주는 셈
        for g in c["gold"]:
            assert 1 <= g["line"] <= len(c["files"][g["file"]].splitlines())
