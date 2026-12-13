"""JET 성능 평가 어댑터 — 적요 검토 지침서를 바꾼 뒤(n1→n2, n2→n3) 정말 좋아졌나. AI 를 다시 부르지 않는다.

    python benchmarks/jet/perf.py [--repo ../jet-assistant]

항목 = 두 결과 파일에 모두 있는 검토 전표
- 이상 전표(정답지에 '적요 이상'이 기대된 것): 맞음 = 의심으로 분류
- 정상 전표(정답지에 없음): 맞음 = 의심하지 않음
  (기준으로만 잡히는 심은 이상은 적요로 판단할 대상이 아니라 뺀다)
묶음 = AI 를 한 번에 부른 40건 (같은 호출의 답은 함께 흔들림)
한계: 각 지침서를 한 번씩만 돌려서 같은 지침서의 흔들림은 모른다
"""

from __future__ import annotations

import argparse
import csv
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(ROOT))

from aieval.perf.compare import Pair, fmt, paired  # noqa: E402
from aieval.perf.ledger import Ledger, Run, fingerprint  # noqa: E402

BATCH = 40
COMPARISONS = [("data_test", "n1", "n2"), ("data_test2", "n2", "n3")]


def read(path: Path) -> list[dict]:
    with path.open(encoding="utf-8-sig") as fh:
        return list(csv.DictReader(fh))


def flagged(rows) -> set[str]:
    return {r["je_id"] for r in rows if r["status"] == "유효" and r["category"] != "정상"}


def pairs(repo: Path, data: str, before: str, after: str) -> tuple[list[Pair], list[Pair]]:
    key = {r["je_id"]: r for r in read(repo / data / "answer_key.csv")}
    a_rows = read(repo / "output" / f"narrative_{before}_{data}.csv")
    b_rows = read(repo / "output" / f"narrative_{after}_{data}.csv")
    fa, fb = flagged(a_rows), flagged(b_rows)
    common = [r["je_id"] for r in a_rows if r["je_id"] in {x["je_id"] for x in b_rows}]
    batch = {j: str(i // BATCH) for i, j in enumerate(common)}
    anomaly, normal = [], []
    for j in common:
        k = key.get(j)
        if k is None:
            normal.append(Pair(j, batch[j], j not in fa, j not in fb))
        elif k["expected_narrative"] or not k["expected_rules"]:
            anomaly.append(Pair(j, batch[j], j in fa, j in fb))
    return anomaly, normal


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--repo", type=Path, default=ROOT.parent / "jet-assistant")
    args = ap.parse_args(argv)
    repo = args.repo.resolve()
    led = Ledger(HERE / "perf_runs.jsonl")
    for data, before, after in COMPARISONS:
        anomaly, normal = pairs(repo, data, before, after)
        print(f"[JET] {data} — 적요 검토 지침서 {before} → {after}")
        for name, ps in (("이상 전표 찾기 (재현율)", anomaly), ("정상 전표를 의심하지 않기 (1 − 오탐률)", normal)):
            r = paired(ps)
            print(f"■ {name}\n  " + fmt(r, before, after).replace("\n", "\n  ") + "\n")
            for prompt, acc, items in ((before, r["acc_a"], [(p.id, p.a) for p in ps]), (after, r["acc_b"], [(p.id, p.b) for p in ps])):
                led.record(Run("jet", f"적요 검토 — {name}", f"{prompt}@{data}", "eval", {"accuracy": round(acc, 4)}, len(ps),
                               note="jet-assistant output/ 결과 파일에서 계산 (AI 재호출 없음)", fingerprint=fingerprint(items)))
    print(f"기록장: {led.path.relative_to(ROOT)} ({len(led.runs())}줄)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
