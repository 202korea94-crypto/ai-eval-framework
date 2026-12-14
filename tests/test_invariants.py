"""검토 모듈 ③ — 도메인 규칙 실행 틀과 돌연변이 만들기 (도메인과 무관한 부분)."""

import textwrap

from aieval.review.invariants import Invariant, run, summary
from aieval.review.mutate import mutants, run_one, sample


def test_run_reports_violations_and_errors():
    invs = [Invariant("A", "구조", "항상 통과", lambda c: []),
            Invariant("B", "재수행", "위반 2건", lambda c: ["x", "y"]),
            Invariant("C", "대조군", "검사 자체가 깨짐", lambda c: c["없는 키"])]
    res = run(invs, {})
    assert [r["ok"] for r in res] == [True, False, False]
    assert res[1]["n"] == 2 and res[2]["n"] == -1           # 검사 오류도 위반으로 (결과 모양이 바뀐 신호)
    assert "위반 2개" in summary(res)


def test_mutants_one_change_each(tmp_path):
    f = tmp_path / "m.py"
    f.write_text(textwrap.dedent('''
        def pick(x, y):
            """설명 문장의 < 는 바뀌면 안 된다"""
            return (x < 3) and not y
    '''), encoding="utf-8")
    ms = mutants(f, "m.py")
    ops = sorted(m.op for m in ms)
    assert ops == sorted(["< → <=", "and → or", "3 → 4", "3 → 2", "not 제거"])
    assert all("설명 문장의 < 는" in m.source for m in ms)     # docstring 은 그대로
    assert len(sample(ms, 2, seed=1)) == 2 and sample(ms, 2, 1) == sample(ms, 2, 1)


def test_run_one_restores_file(tmp_path):
    (tmp_path / "m.py").write_text("X = 1\n", encoding="utf-8")
    m = mutants(tmp_path / "m.py", "m.py")[0]
    import sys
    r = run_one(tmp_path, m, {"check": [sys.executable, "-c", "import m, sys; sys.exit(m.X != 1)"]})
    assert r["check"] is True                                  # 돌연변이(X=2 또는 0)를 잡음
    assert (tmp_path / "m.py").read_text(encoding="utf-8") == "X = 1\n"   # 원래대로 되돌림


def test_run_one_cleans_leftover_mutant(tmp_path):
    # 강제 종료로 다른 파일에 이전 돌연변이가 남아 있어도, pristine 을 주면 원본으로 덮고 시작한다
    (tmp_path / "a.py").write_text("X = 1\n", encoding="utf-8")
    (tmp_path / "b.py").write_text("Y = 999\n", encoding="utf-8")          # 남은 돌연변이 (원본은 Y = 1)
    pristine = {"a.py": b"X = 1\n", "b.py": b"Y = 1\n"}
    m = [x for x in mutants(tmp_path / "a.py", "a.py") if x.op == "1 → 2"][0]
    import sys
    r = run_one(tmp_path, m, {"check": [sys.executable, "-c", "import b, sys; sys.exit(b.Y != 1)"]}, pristine=pristine)
    assert r["check"] is False                                             # b.py 가 원본으로 돌아왔으므로 통과
    assert (tmp_path / "a.py").read_bytes() == b"X = 1\n"


def test_run_one_stages_stop_at_first_catch(tmp_path):
    # 단계 목록: 앞 단계가 잡으면 뒤 단계는 건너뜀, 못 잡으면 끝까지 → 판정은 전부 돌린 것과 같다
    import sys
    (tmp_path / "m.py").write_text("X = 1\n", encoding="utf-8")
    m = [x for x in mutants(tmp_path / "m.py", "m.py") if x.op == "1 → 2"][0]
    passes = [sys.executable, "-c", "pass"]
    catches = [sys.executable, "-c", "import m, sys; sys.exit(m.X != 1)"]
    marker = tmp_path / "ran.txt"
    later = [sys.executable, "-c", f"open(r'{marker}', 'w').write('x')"]
    r = run_one(tmp_path, m, {"t": [catches, later]})
    assert r["t"] is True and r["t_stage"] == 1 and not marker.exists()
    r = run_one(tmp_path, m, {"t": [passes, catches]})
    assert r["t"] is True and r["t_stage"] == 2
    r = run_one(tmp_path, m, {"t": [passes, passes]})
    assert r["t"] is False


def test_text_mutant_keeps_comments_and_lines():
    # AI 에게 보여 줄 돌연변이는 원본 글자에 적용 — 주석·줄 번호가 그대로여야 공정 (F8)
    from aieval.review.mutant_review import same_structure, text_mutant
    src = "def f(x, y):\n    # 3 이상이면 선별\n    return x >= 3 and not y  # 끝\n"
    import tempfile, pathlib
    d = pathlib.Path(tempfile.mkdtemp()); (d / "m.py").write_text(src, encoding="utf-8")
    for m in mutants(d / "m.py", "m.py"):
        t = text_mutant(src, int(m.id.rsplit(":", 1)[1]))
        assert t is not None and same_structure(t, m.source), m.op
        assert "# 3 이상이면 선별" in t and "# 끝" in t and t.count("\n") == src.count("\n")
