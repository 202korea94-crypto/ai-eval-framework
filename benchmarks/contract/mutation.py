"""계약서 돌연변이 측정 — 기존 자동 테스트(139개)와 도메인 규칙 검사가 '처음 보는 버그'를 각각 몇 개 잡나.

    python benchmarks/contract/mutation.py [--repo ../contract-to-action] [--n 160] [--workers N]   # AI 비용 없음
    python benchmarks/contract/mutation.py --report

어느 파이썬으로? 계약서 테스트를 돌리므로 계약서의 패키지(pymupdf·streamlit)가 있어야 한다.
aieval 쪽은 기본 라이브러리만 쓰므로, 계약서 프로젝트의 가상환경 파이썬으로 실행하는 것이 가장 간단하다:
    ..\contract-to-action\.venv\Scripts\python benchmarks/contract/mutation.py
(pymupdf 가 요구하는 onnxruntime 은 최신 파이썬용 설치 파일이 없을 수 있다 — 2026-12 집 PC 에서 겪음)

대상: 검증 규칙(renewal_rules), 승인·업무 저장소(task_store), 원문 대조(common)
주의: task_store 의 DB 규칙(트리거·UNIQUE)은 SQL 문자열이라 돌연변이가 건드리지 않는다 → 코드 쪽 검사가 망가져도 DB 가 막는 경우가 많다
"""

from __future__ import annotations

import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(ROOT))

from aieval.review.campaign import Spec, cli  # noqa: E402

TARGETS = ["renewal_rules.py", "task_store.py", "common.py"]
TESTS = ["test_renewal.py", "test_review_app.py"]
# common.py 는 검증 규칙이 쓰는 원문 대조 부분만 (나머지는 평가용 점수·데이터셋 나누기 — 제품 동작이 아님)
ALLOW = {"common.py": {"verify_evidence", "normalize_text", "_CHAR_MAP", "MIN_EVIDENCE_CHARS"}}
QUICK = {"renewal_rules.py": ["test_renewal.py"], "task_store.py": ["test_renewal.py"], "common.py": ["test_renewal.py"]}


def tests(work: Path, target: str | None) -> list[list[str]]:
    pytest = [sys.executable, "-m", "pytest", "-x", "-q", "-p", "no:cacheprovider"]
    quick = QUICK.get(target, [])
    rest = [t for t in TESTS if t not in quick]
    return ([pytest + quick] if quick else []) + [pytest + rest]


def spec(name=None) -> Spec:
    return Spec(name=name or "contract", project="contract", targets=TARGETS, invariants=HERE / "invariants.py",
                tests=tests, ledger=HERE / "mutation_runs.jsonl", out=ROOT / "output" / "mutation", allow=ALLOW,
                ignore=("output", ".env", "__pycache__", ".git", ".venv", ".pytest_cache", "*.db", "archive"))


if __name__ == "__main__":
    sys.exit(cli(spec, ROOT.parent / "contract-to-action"))
