"""XBRL 성능 평가 어댑터 — xbrl-checker 의 결과 파일을 공통 틀(aieval.perf)에 넣는다. AI 를 다시 부르지 않는다.

    python benchmarks/xbrl/perf.py [--repo ../xbrl-checker]

1) B1(이월+검색, AI 없음) vs 이월+AI: 평가용 14개사 1,602칸을 짝지어 비교 — 정확 일치 / 확장 판단 포함 두 기준 (E21)
   묶음 = 공시×연결/별도 (표 하나의 칸은 같은 행·열 판단을 공유)
2) 흔들림: AI 3번 답 각각만 썼을 때 vs 다수결 — 이월 안 된 1,183칸 (E19: 같은 질문에도 답이 바뀜)
3) 평가 기록장(perf_runs.jsonl)에 남김 — 평가용은 같은 버전에 한 번만
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(ROOT))

from aieval.perf.compare import Pair, fmt, paired, stability  # noqa: E402
from aieval.perf.ledger import Ledger, Run, fingerprint  # noqa: E402

EXT = "EXTENSION"
MODEL = "gpt-5.4-mini-2026-03-17"


def is_standard(q: str | None) -> bool:
    return bool(q) and q.split(":")[0] in ("ifrs-full", "dart")


def right(pick, gold) -> bool:
    return pick == gold or (not is_standard(gold) and pick == EXT)


def load(repo: Path, group: str):
    out = repo / "output" / "recommender"
    cells = [c for c in map(json.loads, (out / "cells.jsonl").read_text(encoding="utf-8").splitlines()) if c["group"] == group]
    ai = {(d["company"], d["scope"], d["row_label"], d["col_label"]): d
          for d in map(json.loads, (out / f"ai_cells_{group}.jsonl").read_text(encoding="utf-8").splitlines())}
    return cells, ai


def pairs(cells, ai, mode: str) -> list[Pair]:
    out = []
    for i, c in enumerate(cells):
        gold_dims = [m for _, m in c["gold_dims"]]
        b1 = c["b1"] == c["gold_concept"] and c["b1_dims"] == gold_dims
        if c["source"] == "이월":
            concept, dims = c["b1"], c["b1_dims"]
        else:
            a = ai[(c["company"], c["scope"], c["row_label"], c["col_label"])]
            concept, dims = a["ai_concept"], a["ai_dims"]
        if mode == "exact":
            ok = concept == c["gold_concept"] and list(dims) == gold_dims
        else:
            ok = right(concept, c["gold_concept"]) and len(dims) == len(gold_dims) and all(right(p, g) for p, g in zip(dims, gold_dims))
        out.append(Pair(f"{c['rcept_no']}|{c['scope']}|{c['row_label']}|{c['col_label']}|{i}", f"{c['rcept_no']}|{c['scope']}", b1, ok))
    return out


def per_sample(repo: Path, cells, group: str) -> dict[str, float]:
    """AI 3번 답 각각을 따로 썼을 때의 정확도(확장 판단 포함) — 저장된 응답에서 다시 계산."""
    sys.path.insert(0, str(repo))
    from app.recommender.chooser import N_SAMPLES, build_tables, cache_key, validate
    from app.recommender.specs import PPE
    out_dir = repo / "output" / "recommender"
    info = json.loads((out_dir / "candidates.json").read_text(encoding="utf-8"))
    todo = [c for c in cells if c["source"] == "검색"]
    tables = build_tables(todo, info, PPE.name)
    by_key = {t.key: t for t in tables}
    accs = {}
    for k in range(N_SAMPLES):
        picks = {}
        for t in tables:
            p = out_dir / "ai_cache" / f"{cache_key(MODEL, t.payload, k, PPE.system_prompt, PPE.prompt_version)}.json"
            raw = json.loads(p.read_text(encoding="utf-8"))["raw"] if p.exists() else {}
            picks[t.key], _ = validate(raw, t)
        good = 0
        for c in todo:
            t = by_key[(c["rcept_no"], c["scope"])]
            pk = picks[t.key]
            concept = pk[t.row_id[c["row_label"]]].qname
            dims = [pk[t.part_id[p]].qname for p in c["col_label"].split(" / ")]
            gold_dims = [m for _, m in c["gold_dims"]]
            good += right(concept, c["gold_concept"]) and len(dims) == len(gold_dims) and all(right(p, g) for p, g in zip(dims, gold_dims))
        accs[f"답 {k + 1}만"] = good / len(todo)
    return accs


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--repo", type=Path, default=ROOT.parent / "xbrl-checker")
    args = ap.parse_args(argv)
    repo = args.repo.resolve()
    cells, ai = load(repo, "평가")
    led = Ledger(HERE / "perf_runs.jsonl")
    print(f"[XBRL] 평가용 유형자산 변동표 {len(cells)}칸 — B1(AI 없음) vs 이월+AI\n")
    for mode, name in (("exact", "정확 일치"), ("ext", "확장 판단 포함")):
        ps = pairs(cells, ai, mode)
        r = paired(ps)
        print(f"■ {name}\n  " + fmt(r, "B1", "이월+AI").replace("\n", "\n  ") + "\n")
        for system, version, acc, items in (("B1 이월+검색", "7-2c", r["acc_a"], [(p.id, p.a) for p in ps]),
                                            ("이월+AI", "7-3.v3", r["acc_b"], [(p.id, p.b) for p in ps])):
            led.record(Run("xbrl", f"{system} ({name})", version, "eval", {"accuracy": round(acc, 4)}, len(ps),
                           note="7-3·7-4 결과 파일에서 계산 (AI 재호출 없음)", fingerprint=fingerprint(items)))
    todo = [c for c in cells if c["source"] == "검색"]
    voted = sum(ai[(c["company"], c["scope"], c["row_label"], c["col_label"])]["최종"] for c in todo) / len(todo)
    accs = per_sample(repo, cells, "평가")
    s = stability(list(accs.values()))
    print(f"■ 흔들림 — 이월 안 된 {len(todo)}칸, 확장 판단 포함")
    print("  " + " · ".join(f"{k} {v:.1%}" for k, v in accs.items()) + f" → 폭 {s['spread'] * 100:.1f}%p · 3번 다수결 {voted:.1%}")
    print(f"\n기록장: {led.path.relative_to(ROOT)} ({len(led.runs())}줄)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
