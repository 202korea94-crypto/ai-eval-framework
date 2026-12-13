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
