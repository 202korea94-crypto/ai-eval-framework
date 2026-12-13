"""계약서 성능 평가 어댑터 — 검증 규칙을 바꾼 뒤(v3→v5·v6) 정말 좋아졌나. AI 를 다시 부르지 않는다.

    python benchmarks/contract/revalidate.py   # 먼저: 규칙 버전별 재판정 (output/contract/)
    python benchmarks/contract/perf.py

두 가지를 짝지어 본다 (같은 AI 답변, 규칙만 다름)
- 쓸모 ①: 자동갱신이 실제로 있는 계약 중 '바로 승인(READY) 또는 담당자 입력(NEEDS_INPUT)' — 원래 README 의 '승인+입력' 건수
- 쓸모 ②: 그중 입력이 정말 '값 하나'인 것 — README 는 ①을 '값 하나만 입력'이라 불렀지만 v5 부터 두 값(기산일+통지기간)인 건이 섞임
- 안전: 검증 통과 오류(READY 인데 틀림) · 업무 누락(있는데 '해당 없음') — 0 이어야 하는 지표라 건수로 본다
묶음 = 계약 하나 (계약끼리는 독립)

데이터셋마다 의미가 다르다 — 기록장에도 남긴다
- test2: v4·v5 를 만든 뒤 새로 뽑음, v6 은 dev 로만 만듦 → 오염 없는 비교 ★
- test : v4·v5 가 이 세트의 사람 검토에서 나옴 → '평가 데이터를 보고 고친' 낙관적 비교
- dev  : 규칙을 만든 데이터
"""

from __future__ import annotations

import csv
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(ROOT))

from aieval.perf.compare import Pair, fmt, paired  # noqa: E402
from aieval.perf.ledger import Ledger, Run, fingerprint  # noqa: E402

IN = ROOT / "output" / "contract"
COMPARISONS = [("test2", "v3", "v5", "eval", "오염 없음 — v4·v5 이후 새로 뽑은 세트"),
               ("test2", "v3", "v6", "eval", "오염 없음 — v6 은 dev 로만 만듦"),
               ("test", "v3", "v5", "eval", "오염 — v4·v5 가 이 세트 검토에서 나옴 (낙관적)"),
               ("dev", "v3", "v6", "dev", "규칙을 만든 데이터")]


def read(s: str, v: str) -> dict[str, dict]:
    with open(IN / f"{s}_{v}.csv", encoding="utf-8-sig", newline="") as fh:
        return {r["contract"]: r for r in csv.DictReader(fh)}


def approvable(r: dict) -> bool:
    return r["status"] in ("READY", "NEEDS_INPUT")


def actionable(r: dict) -> bool:
    return r["status"] == "READY" or (r["status"] == "NEEDS_INPUT" and len(r["needs"].split()) == 1)


def main() -> int:
    if not IN.exists():
        print("먼저 python benchmarks/contract/revalidate.py 를 실행하세요")
        return 1
    led = Ledger(HERE / "perf_runs.jsonl")
    for s, a, b, split, note in COMPARISONS:
        ra, rb = read(s, a), read(s, b)
        has = [c for c in ra if ra[c]["gold_renewal"] == "True"]
        print(f"[계약서] {s} — 규칙 {a} → {b}  ({note})")
        for label, fn in (("바로 승인 또는 담당자 입력", approvable), ("바로 승인 또는 값 하나만 입력", actionable)):
            r = paired([Pair(c, c, fn(ra[c]), fn(rb[c])) for c in has])
            print(f"■ 쓸모: 자동갱신 {len(has)}건 중 {label}\n  " + fmt(r, a, b).replace("\n", "\n  "))
        for name, key in (("검증 통과 오류", "false_accept"), ("업무 누락", "missed_task")):
            na = sum(x[key] == "True" for x in ra.values())
            nb = sum(x[key] == "True" for x in rb.values())
            new = sorted(c for c in rb if rb[c][key] == "True" and ra[c][key] != "True")
            print(f"■ 안전 · {name}: {a} {na}건 → {b} {nb}건" + (f"  (새로 생김: {', '.join(c[:40] for c in new)})" if new else ""))
        blocked = lambda rr: sum(rr[c]["status"] == "BLOCKED" for c in has)
        print(f"  참고 · 원문 재확인(BLOCKED): {a} {blocked(ra)}건 → {b} {blocked(rb)}건\n")
        for v, rr in ((a, ra), (b, rb)):
            items = [(c, rr[c]["status"], rr[c]["needs"]) for c in sorted(rr)]
            metrics = {"approvable": sum(approvable(rr[c]) for c in has), "actionable_one_input": sum(actionable(rr[c]) for c in has), "renewal_n": len(has),
                       "false_accept": sum(x["false_accept"] == "True" for x in rr.values()),
                       "missed_task": sum(x["missed_task"] == "True" for x in rr.values())}
            led.record(Run("contract", "자동갱신 검증 규칙", f"{v}@{s}", split, metrics, len(rr),
                           note=f"{note} · r2 프롬프트 저장 답변 재판정 (AI 재호출 없음)", fingerprint=fingerprint(items)))
    print(f"기록장: {led.path.relative_to(ROOT)} ({len(led.runs())}줄)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
