"""검토자 벤치마크 실행 — 정답 버그를 심은 사례로 검토자의 재현율·헛경보를 잰다.

    python -m factory.review.bench                          # 기본: benchmarks/xbrl, 두 모델, 사례마다 3번
    python -m factory.review.bench --bench benchmarks/xbrl --models gpt-5.4-2026-03-05 --runs 3

벤치마크 폴더 = meta.json(맥락·허용 줄 차이) + cases/*.json(파일·정답 줄). 도메인이 바뀌어도 이 코드는 그대로.
채점 (코드): 정답 줄 ±tolerance 를 severity high·medium 으로 짚으면 '잡음'. 깨끗한 사례의 high·medium 지적 = 헛경보 후보(사람 판정)
같은 입력은 output/cache/review 의 저장본을 다시 쓴다 → 다시 돌려도 비용 0, 결과 같음.
"""

from __future__ import annotations

import argparse
import json
import sys
from collections import Counter
from pathlib import Path

from factory.review.reviewer import EVIDENCE_VERSION, PROMPT_VERSION, review
from factory.settings import ROOT, get_settings

CACHE = ROOT / "output" / "cache" / "review"
MODELS = ["gpt-5.4-mini-2026-03-17", "gpt-5.4-2026-03-05"]


def hit(findings: list[dict], gold: list[dict], tol: int = 3, severities=("high", "medium")) -> bool:
    return any(f.get("severity") in severities and f.get("file") == g["file"] and abs(int(f.get("line", -99)) - g["line"]) <= tol
               for f in findings for g in gold)


def load_bench(path: Path) -> tuple[dict, list[dict]]:
    meta = json.loads((path / "meta.json").read_text(encoding="utf-8"))
    cases = [json.loads(p.read_text(encoding="utf-8")) for p in sorted((path / "cases").glob("*.json"))]
    return meta, cases


def run(client, meta: dict, cases: list[dict], model: str, runs: int, cache: Path = CACHE,
        evidence: dict[str, dict] | None = None) -> dict:
    tol = meta.get("tolerance", 3)
    k, usage, rows, errors = Counter(), Counter(), [], 0
    for c in cases:
        hits = loose = alarms = 0
        kept = []
        for i in range(runs):
            r = review(client, model, c["files"], meta["context"], cache, i,
                       evidence[c["id"]] if evidence is not None else None)
            errors += bool(r.get("error"))
            if not r.get("cached"):
                usage.update(r.get("usage") or {})
            f = r["findings"]
            k["지적"] += len(f)
            if c["kind"] == "bug":
                hits += hit(f, c["gold"], tol)
                loose += hit(f, c["gold"], tol, ("high", "medium", "low"))
            else:
                serious = [x for x in f if x["severity"] in ("high", "medium")]
                alarms += len(serious)
                kept += serious
        rows.append({"id": c["id"], "kind": c["kind"], "origin": c["origin"], "hits": hits, "loose": loose,
                     "alarms": alarms, "alarm_examples": kept[:6]})
        if c["kind"] == "bug":
            k["버그 실행"] += runs; k["잡음"] += hits; k["사례 전부"] += hits == runs; k["사례 한 번이라도"] += hits > 0
        else:
            k["깨끗한 실행"] += runs; k["헛경보 후보"] += alarms
    return {"counts": dict(k), "usage": dict(usage), "errors": errors, "rows": rows}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--bench", type=Path, default=ROOT / "benchmarks" / "xbrl")
    ap.add_argument("--models", nargs="+", default=MODELS)
    ap.add_argument("--runs", type=int, default=3)
    ap.add_argument("--evidence", action="store_true", help="실행 기록(benchmarks/<이름>/evidence/)을 같이 보여 줌 = 지침 review.v2")
    args = ap.parse_args(argv)
    meta, cases = load_bench(args.bench)
    evidence = None
    if args.evidence:
        ev_dir = args.bench / "evidence"
        evidence = {c["id"]: json.loads((ev_dir / f"{c['id']}.json").read_text(encoding="utf-8")) for c in cases
                    if (ev_dir / f"{c['id']}.json").exists()}
        missing = [c["id"] for c in cases if c["id"] not in evidence]
        if missing:
            print(f"실행 기록이 없는 사례: {missing} — 먼저 harness 실행")
            return 2
    if not cases:
        print(f"사례가 없습니다: {args.bench}/cases")
        return 2
    s = get_settings()
    client = None
    if s.has_openai_key():
        from openai import OpenAI
        client = OpenAI(api_key=s.openai_api_key.get_secret_value(), timeout=300, max_retries=2)
    else:
        print("OpenAI 키가 없어 저장본만 씁니다 (없는 입력은 '실패'로 셈). 새로 돌리려면 .env 에 OPENAI_API_KEY")

    summary = {}
    nb = sum(c["kind"] == "bug" for c in cases)
    for model in args.models:
        res = run(client, meta, cases, model, args.runs, evidence=evidence)
        k, u = res["counts"], res["usage"]
        print(f"\n[{model}] 벤치 {meta['name']} · 지침 {EVIDENCE_VERSION if evidence else PROMPT_VERSION} · 사례마다 {args.runs}번 · 새 호출 토큰 입력 {u.get('input', 0):,} / 출력 {u.get('output', 0):,} · 실패 {res['errors']}")
        print(f"  재현율(실행 단위): {k.get('잡음', 0)}/{k.get('버그 실행', 0)} = {k.get('잡음', 0) / max(k.get('버그 실행', 1), 1):.0%} · "
              f"버그 {nb}개 중 {args.runs}번 다 잡음 {k.get('사례 전부', 0)} · 한 번이라도 {k.get('사례 한 번이라도', 0)}")
        print(f"  깨끗한 코드 {k.get('깨끗한 실행', 0)}번 실행에서 high·medium 지적 {k.get('헛경보 후보', 0)}건 (사람이 판정)")
        for r in res["rows"]:
            mark = f"{r['hits']}/{args.runs} (low 포함 {r['loose']})" if r["kind"] == "bug" else f"지적 {r['alarms']}건"
            print(f"   - {r['id']:24} {r['origin']:4} {mark}")
        summary[model] = res
    out = args.bench / ("results_evidence.json" if evidence else "results.json")
    out.write_text(json.dumps({"prompt_version": EVIDENCE_VERSION if evidence else PROMPT_VERSION, "runs": args.runs, "summary": summary},
                              ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"\n결과: {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
