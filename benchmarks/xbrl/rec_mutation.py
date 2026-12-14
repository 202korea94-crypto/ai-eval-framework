"""XBRL 태깅 추천기 돌연변이 측정 (F10) — 기존 자동 테스트(182개)와 도메인 규칙이 '처음 보는 버그'를 각각 몇 개 잡나.

    python benchmarks/xbrl/rec_mutation.py [--repo ../xbrl-checker] [--n 160] [--workers N]   # AI 비용 없음 (저장 응답만)
주의: 추천기는 output/recommender 의 저장 결과를 읽으므로 작업 폴더 사본에 output 을 포함한다
    python benchmarks/xbrl/rec_mutation.py --report

대상: AI 앞뒤의 코드 통제 — chooser(표 만들기·출력 검사·다수결) · decisions(판단 단위·사람 확인) · review(R1·R2) · specs
뺀 것: dataset·baselines (기준선을 만드는 쪽) — 돌연변이마다 13초짜리 기준선 재계산이 필요해서 이번 범위에서 제외 (F10 기록)
어느 파이썬으로? xbrl-checker 의 가상환경 (pydantic·arelle 등). aieval 쪽은 기본 라이브러리만 씀
"""

from __future__ import annotations

import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(ROOT))

from aieval.review.campaign import Spec, cli  # noqa: E402

TARGETS = ["app/recommender/chooser.py", "app/recommender/decisions.py", "app/recommender/review.py", "app/recommender/specs.py"]
QUICK = ["tests/test_chooser.py", "tests/test_recommender.py", "tests/test_specs.py", "tests/test_recommend_ui.py"]


def tests(work: Path, target: str | None) -> list[list[str]]:
    pytest = [sys.executable, "-m", "pytest", "-x", "-q", "-p", "no:cacheprovider"]
    rest = [t for t in sorted(p.relative_to(work).as_posix() for p in (work / "tests").glob("test_*.py")) if t not in QUICK]
    return [pytest + QUICK, pytest + rest]


def spec(name=None) -> Spec:
    return Spec(name=name or "xbrl_rec", project="xbrl", targets=TARGETS, invariants=HERE / "rec_invariants.py",
                tests=tests, ledger=HERE / "mutation_runs.jsonl", out=ROOT / "output" / "mutation",
                ignore=(".env", "__pycache__", ".git", ".venv", ".pytest_cache", "*.db", "approvals"))


if __name__ == "__main__":
    sys.exit(cli(spec, ROOT.parent / "xbrl-checker"))
