"""JET 돌연변이 실행 — 기존 자동 테스트(104개)와 도메인 규칙 검사가 '처음 보는 버그'를 각각 몇 개 잡나.

    python benchmarks/jet/mutation.py [--repo ../jet-assistant] [--n 160] [--workers 2]     # 수십 분, AI 비용 없음
    python benchmarks/jet/mutation.py --report

순서가 중요하다: 도메인 규칙(invariants.py)을 먼저 고정 → 지문을 meta 에 기록 → 그 뒤에 돌연변이를 만든다.
돌연변이 대상: 기준 엔진(jet_rules), 완전성 대사(integrity), 가리기(masking), 전표 묶기(ledger_data)
결과는 output/mutation/jet.jsonl 에 한 줄씩 (중간에 끊겨도 이어서 진행)
"""

from __future__ import annotations

import argparse
import json
import shutil
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(ROOT))

from aieval.review.mutate import done_ids, file_hash, mutants, run_one, sample  # noqa: E402

TARGETS = ["jet_rules.py", "integrity.py", "masking.py", "ledger_data.py"]
# 비튼 파일과 직접 관련된 빠른 테스트 (먼저 돌림). 못 잡으면 나머지 테스트를 전부 돌린다 → 결과는 전체 실행과 같음
QUICK_TESTS = {"jet_rules.py": ["tests/test_rules.py"], "integrity.py": ["tests/test_integrity.py"],
               "ledger_data.py": ["tests/test_rules.py"], "masking.py": []}
OUT = ROOT / "output" / "mutation"
SEED = 0


def make_work(repo: Path, dst: Path):
    if dst.exists():
        return
    shutil.copytree(repo, dst, ignore=shutil.ignore_patterns("output", ".env", "__pycache__", ".git", ".venv", ".pytest_cache"))
    (dst / "output").mkdir()


def checks(work: Path, target: str | None = None):
    pytest = [sys.executable, "-m", "pytest", "-x", "-q", "-p", "no:cacheprovider"]
    quick = QUICK_TESTS.get(target, [])
    rest = sorted(str(p.relative_to(work)).replace("\\", "/") for p in (work / "tests").glob("test_*.py"))
    rest = [t for t in rest if t not in quick]
    tests = ([pytest + quick] if quick else []) + [pytest + rest]
    return {"tests": tests,
            "invariants": [sys.executable, str(HERE / "invariants.py"), "--repo", str(work), "--json",
                           "--cache-dir", str(OUT / "cache")]}


def run(repo: Path, n: int, workers: int, name: str = "jet"):
    OUT.mkdir(parents=True, exist_ok=True)
    meta = {"invariants_sha": file_hash(HERE / "invariants.py"), "seed": SEED, "n": n, "targets": TARGETS,
            "target_sha": {t: file_hash(repo / t) for t in TARGETS}}
    meta_path = OUT / f"{name}_meta.json"
    if meta_path.exists():
        old = json.loads(meta_path.read_text(encoding="utf-8"))
        if old != meta:
            raise SystemExit(f"도메인 규칙이나 대상 코드가 바뀌었습니다 — 이어서 돌리면 섞입니다. 이전: {old}")
    meta_path.write_text(json.dumps(meta, ensure_ascii=False, indent=1), encoding="utf-8")
    allm = [m for t in TARGETS for m in mutants(repo / t, t)]
    chosen = sample(allm, n, SEED)
    out_path = OUT / f"{name}.jsonl"
    todo = [m for m in chosen if m.id not in done_ids(out_path)]
    print(f"돌연변이 전체 {len(allm)}개 → 표본 {len(chosen)}개, 남은 것 {len(todo)}개", flush=True)
    works = [OUT / f"work{i}" for i in range(workers)]
    pristine = {f: (repo / f).read_bytes() for f in TARGETS}
    for w in works:
        make_work(repo, w)
        for f, data in pristine.items():                  # 이전 실행이 남긴 돌연변이 제거
            (w / f).write_bytes(data)
    clean = json.loads(__import__("subprocess").run(checks(works[0])["invariants"], capture_output=True).stdout)
    if not all(r["ok"] for r in clean["results"]):
        raise SystemExit("깨끗한 작업 폴더에서 도메인 규칙 위반 — 작업 폴더가 오염됐거나 규칙이 바뀜")
    import subprocess
    for stage in checks(works[0])["tests"]:                  # 깨끗한 코드에서 테스트가 실패하면 모든 돌연변이를 '잡음'으로 잘못 센다
        r = subprocess.run(stage, cwd=works[0], capture_output=True)
        if r.returncode != 0:
            raise SystemExit("깨끗한 코드에서 JET 테스트가 실패합니다 — 패키지가 빠졌을 수 있습니다:\n"
                             "  python -m pip install -r ../jet-assistant/requirements.txt\n"
                             + r.stdout.decode("utf-8", "replace")[-800:])
    (OUT / f"{name}_clean.json").write_text(json.dumps({"fingerprint": clean["fingerprint"]}), encoding="utf-8")

    def worker(i):
        for k, m in enumerate(todo[i::workers]):
            r = run_one(works[i], m, checks(works[i], m.file), pristine=pristine)
            with out_path.open("a", encoding="utf-8") as fh:
                fh.write(json.dumps(r, ensure_ascii=False) + "\n")
            print(f"[{i}] {k + 1} {m.id} {m.op} tests={r['tests']} inv={r['invariants']}", flush=True)

    with ThreadPoolExecutor(workers) as ex:
        list(ex.map(worker, range(workers)))


def classify(r: dict, clean_fp: str) -> dict:
    try:
        inv = json.loads(r["invariants_out"])
    except (json.JSONDecodeError, KeyError):
        inv = {"results": [], "fingerprint": ""}
    crashed = any(x["code"] == "실행" for x in inv["results"])
    failed = [x["code"] for x in inv["results"] if not x["ok"]]
    return {"crash": crashed, "silent": inv.get("fingerprint") == clean_fp and not crashed, "failed": failed}


def report(name: str = "jet"):
    rows = [json.loads(l) for l in (OUT / f"{name}.jsonl").read_text(encoding="utf-8").splitlines() if l.strip()]
    clean_fp = json.loads((OUT / f"{name}_clean.json").read_text(encoding="utf-8"))["fingerprint"]
    for r in rows:
        r.update(classify(r, clean_fp))
    n = len(rows)
    t, i = (lambda r: r["tests"]), (lambda r: r["invariants"])
    print(f"[JET 돌연변이] {n}개 (대상 {', '.join(TARGETS)})\n")
    print(f"  기존 테스트가 잡음     {sum(map(t, rows)):>4}  ({sum(map(t, rows)) / n:.0%})")
    print(f"  도메인 규칙이 잡음     {sum(map(i, rows)):>4}  ({sum(map(i, rows)) / n:.0%})")
    print(f"  둘 중 하나라도         {sum(t(r) or i(r) for r in rows):>4}  ({sum(t(r) or i(r) for r in rows) / n:.0%})")
    print(f"  테스트만 잡음          {sum(t(r) and not i(r) for r in rows):>4}")
    print(f"  도메인 규칙만 잡음     {sum(i(r) and not t(r) for r in rows):>4}   ← 기존 테스트가 놓친 것을 더 잡은 것")
    nb = [r for r in rows if not t(r) and not i(r)]
    print(f"  둘 다 못 잡음          {len(nb):>4}   (이 데이터에서 결과가 그대로인 것 {sum(r['silent'] for r in nb)}개 — 동등 돌연변이 후보)")
    print(f"  (프로그램이 아예 죽은 것 {sum(r['crash'] for r in rows)}개 — 누구나 잡는 쉬운 돌연변이)")
    live = [r for r in rows if not r["crash"] and not r["silent"]]
    print(f"\n■ 결과가 실제로 바뀐 돌연변이만 ({len(live)}개 — 죽지도 않고, 이 데이터에서 결과가 달라진 것)")
    print(f"  기존 테스트 {sum(map(t, live))} · 도메인 규칙 {sum(map(i, live))} · 둘 중 하나 {sum(t(r) or i(r) for r in live)}"
          f" · 규칙만 {sum(i(r) and not t(r) for r in live)} · 테스트만 {sum(t(r) and not i(r) for r in live)}")
    print("\n■ 파일별 (테스트 / 규칙 / 전체)")
    for f in TARGETS:
        rs = [r for r in rows if r["file"] == f]
        if rs:
            print(f"  {f:<15} {sum(map(t, rs)):>3} / {sum(map(i, rs)):>3} / {len(rs)}")
    from collections import Counter
    who = Counter(c for r in rows if r["invariants"] and not r["tests"] for c in r["failed"])
    print("\n■ 테스트가 놓친 것을 잡은 규칙:", ", ".join(f"{k} {v}" for k, v in who.most_common()))
    print("\n■ 결과가 바뀌었는데 둘 다 못 잡은 것 (사람이 볼 것)")
    for r in [r for r in live if not t(r) and not i(r)]:
        print(f"  {r['id']}  {r['op']}")
    from aieval.perf.ledger import Ledger, Run, fingerprint
    meta = json.loads((OUT / f"{name}_meta.json").read_text(encoding="utf-8"))
    led = Ledger(HERE / "mutation_runs.jsonl")
    for name, fn in (("기존 테스트", t), ("도메인 규칙", i)):
        status = led.record(Run("jet", f"돌연변이 검출 — {name}", meta["invariants_sha"], "eval",
                                {"killed": sum(map(fn, rows)), "killed_live": sum(map(fn, live)), "live": len(live)}, n,
                                note=f"표본 seed {meta['seed']}, 대상 {meta['target_sha']}",
                                fingerprint=fingerprint([(r["id"], fn(r)) for r in rows])))
        print(f"기록장({name}): {status}")
    return rows


def compare(a: str, b: str):
    """두 실행의 돌연변이별 판정 비교 — 속도 개선 뒤에도 결과가 같은지 확인용."""
    load = lambda n: {r["id"]: r for r in map(json.loads, (OUT / f"{n}.jsonl").read_text(encoding="utf-8").splitlines()) if r}
    ra, rb = load(a), load(b)
    common = sorted(set(ra) & set(rb))
    diff = [(i, k, ra[i][k], rb[i][k]) for i in common for k in ("tests", "invariants") if ra[i][k] != rb[i][k]]
    print(f"{a} vs {b}: 공통 {len(common)}개, 판정이 다른 것 {len(diff)}개")
    for d in diff[:20]:
        print("  ", d)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--repo", type=Path, default=ROOT.parent / "jet-assistant")
    ap.add_argument("--n", type=int, default=160)
    ap.add_argument("--workers", type=int, default=max(1, (__import__("os").cpu_count() or 2) - 1),
                    help="동시에 돌릴 작업 수 (기본: CPU 수 − 1)")
    ap.add_argument("--name", default="jet", help="결과 파일 이름 (output/mutation/<이름>.jsonl)")
    ap.add_argument("--compare", default=None, help="다른 결과 파일과 돌연변이별 판정이 같은지 비교")
    ap.add_argument("--report", action="store_true")
    args = ap.parse_args(argv)
    if args.compare:
        compare(args.name, args.compare)
    elif args.report:
        report(args.name)
    else:
        import time
        t0 = time.time()
        run(args.repo.resolve(), args.n, args.workers, args.name)
        print(f"걸린 시간 {(time.time() - t0) / 60:.1f}분 (작업 {args.workers}개 동시)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
