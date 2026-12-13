"""JET 돌연변이 측정 — 기존 자동 테스트(104개)와 도메인 규칙 검사가 '처음 보는 버그'를 각각 몇 개 잡나.

    python benchmarks/jet/mutation.py [--repo ../jet-assistant] [--n 160] [--workers N]   # 집 PC 약 5분, AI 비용 없음
    python benchmarks/jet/mutation.py --report
    python benchmarks/jet/mutation.py --name pc --compare jet                             # 두 실행의 판정 비교

실행 틀은 aieval/review/campaign.py (도메인 공통). 여기는 JET 설정만.
"""

from __future__ import annotations

import ast
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(ROOT))

from aieval.review.campaign import Spec, cli  # noqa: E402

TARGETS = ["jet_rules.py", "integrity.py", "masking.py", "ledger_data.py"]
# 비튼 파일과 직접 관련된 빠른 테스트 먼저 → 못 잡으면 나머지 전부 (판정은 전부 돌린 것과 같음)
QUICK_TESTS = {"jet_rules.py": ["tests/test_rules.py"], "integrity.py": ["tests/test_integrity.py"],
               "ledger_data.py": ["tests/test_rules.py"], "masking.py": []}
# 도메인 규칙을 쓴 기준 함수 (나머지는 '안 쓴 범위')
COVERED = {"r01_after_year_end", "r02_weekend_holiday", "r03_late_night", "r04_round_amount", "r05_self_or_no_approval",
           "r08_over_performance_materiality", "r11_backdated", "r12_period_end_large", "r16_unauthorized_user",
           "r17_executive_entry", "r18_manual", "r19_suspense_accounts", "r20_estimate_accounts", "r21_related_party",
           "apply_rules", "_ids", "_flag"}


def tests(work: Path, target: str | None) -> list[list[str]]:
    pytest = [sys.executable, "-m", "pytest", "-x", "-q", "-p", "no:cacheprovider"]
    quick = QUICK_TESTS.get(target, [])
    rest = [t for t in sorted(p.relative_to(work).as_posix() for p in (work / "tests").glob("test_*.py")) if t not in quick]
    return ([pytest + quick] if quick else []) + [pytest + rest]


def spec(name=None) -> Spec:
    return Spec(name=name or "jet", project="jet", targets=TARGETS, invariants=HERE / "invariants.py", tests=tests,
                ledger=HERE / "mutation_runs.jsonl", out=ROOT / "output" / "mutation",
                ignore=("output", ".env", "__pycache__", ".git", ".venv", ".pytest_cache"))


_funcs = None


def area(r: dict, repo: Path) -> str:
    global _funcs
    if r["file"] == "jet_rules.py":
        if _funcs is None:
            src = repo / "jet_rules.py"
            _funcs = [(n.lineno, n.end_lineno, n.name) for n in ast.parse(src.read_text(encoding="utf-8")).body
                      if isinstance(n, ast.FunctionDef)]
        fn = next((nm for a, b, nm in _funcs if a <= r["line"] <= b), "")
        return "규칙 범위" if fn in COVERED else "범위 밖"
    if r["file"] == "integrity.py":
        return "규칙 범위" if r["line"] < 94 else "범위 밖"
    return "규칙 범위" if r["file"] == "masking.py" else "범위 밖"


if __name__ == "__main__":
    sys.exit(cli(spec, ROOT.parent / "jet-assistant", area))
