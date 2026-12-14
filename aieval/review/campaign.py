"""돌연변이 측정 한 판(campaign) — 도메인과 무관한 실행·요약. 도메인별 설정은 benchmarks/<도메인>/mutation.py 의 Spec.

순서 (오염 방지): 도메인 규칙 고정 → 지문 기록(meta) → 돌연변이 생성 → 돌연변이마다 기존 테스트 · 도메인 규칙 실행
안전장치: 깨끗한 코드에서 규칙 위반 0 · 테스트 통과를 확인한 뒤 시작, 돌연변이마다 원본 파일로 덮어쓰고 시작(pristine)
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

from aieval.review.mutate import done_ids, file_hash, mutants, run_one, sample, utf8_env


@dataclass
class Spec:
    name: str                                   # 결과 파일 이름 (output/mutation/<name>.jsonl)
    project: str                                # 기록장 프로젝트 이름
    targets: list[str]                          # 돌연변이를 만들 파일 (저장소 기준 경로)
    invariants: Path                            # 도메인 규칙 스크립트 (--repo, --json, --cache-dir 를 받음)
    tests: Callable[[Path, str | None], list[list[str]]]    # (작업 폴더, 비튼 파일) → 테스트 단계 명령들
    ledger: Path                                # 기록장 파일
    out: Path                                   # 결과 폴더
    ignore: tuple[str, ...] = ("output", ".env", "__pycache__", ".git", ".venv", ".pytest_cache", "*.db")
    seed: int = 0
    allow: dict[str, set[str]] = field(default_factory=dict)   # 파일 → 돌연변이를 만들 최상위 함수·변수 이름 (없으면 파일 전체)
    extra: dict = field(default_factory=dict)


def _allowed_lines(path: Path, names: set[str]) -> set[int]:
    import ast
    lines = set()
    for node in ast.parse(path.read_text(encoding="utf-8")).body:
        nm = getattr(node, "name", None) or next((t.id for t in getattr(node, "targets", []) if hasattr(t, "id")), None)
        if nm in names:
            lines |= set(range(node.lineno, node.end_lineno + 1))
    return lines


def candidates(spec: "Spec", repo: Path):
    out = []
    for t in spec.targets:
        ms = mutants(repo / t, t)
        if t in spec.allow:
            ok = _allowed_lines(repo / t, spec.allow[t])
            ms = [m for m in ms if m.line in ok]
        out += ms
    return out


def _inv_cmd(spec: Spec, work: Path) -> list[str]:
    return [sys.executable, str(spec.invariants), "--repo", str(work), "--json", "--cache-dir", str(spec.out / "cache")]


def run(spec: Spec, repo: Path, n: int, workers: int) -> None:
    spec.out.mkdir(parents=True, exist_ok=True)
    meta = {"invariants_sha": file_hash(spec.invariants), "seed": spec.seed, "n": n, "targets": spec.targets,
            "allow": {k: sorted(v) for k, v in spec.allow.items()},
            "target_sha": {t: file_hash(repo / t) for t in spec.targets}}
    meta_path = spec.out / f"{spec.name}_meta.json"
    if meta_path.exists() and json.loads(meta_path.read_text(encoding="utf-8")) != meta:
        raise SystemExit(f"도메인 규칙이나 대상 코드가 바뀌었습니다 — 이어서 돌리면 섞입니다. --name 을 바꾸세요")
    meta_path.write_text(json.dumps(meta, ensure_ascii=False, indent=1), encoding="utf-8")
    chosen = sample(candidates(spec, repo), n, spec.seed)
    out_path = spec.out / f"{spec.name}.jsonl"
    todo = [m for m in chosen if m.id not in done_ids(out_path)]
    print(f"돌연변이 표본 {len(chosen)}개, 남은 것 {len(todo)}개 · 작업 {workers}개 동시", flush=True)
    pristine = {f: (repo / f).read_bytes() for f in spec.targets}
    works = [spec.out / f"{spec.name}_work{i}" for i in range(workers)]
    for w in works:
        if not w.exists():
            shutil.copytree(repo, w, ignore=shutil.ignore_patterns(*spec.ignore))
        for f, data in pristine.items():                     # 이전 실행이 남긴 돌연변이 제거
            (w / f).write_bytes(data)
    out = subprocess.run(_inv_cmd(spec, works[0]), capture_output=True, env=utf8_env())
    try:
        clean = json.loads(out.stdout)
    except json.JSONDecodeError:
        raise SystemExit("깨끗한 코드에서 도메인 규칙 검사의 출력을 읽지 못했습니다:\n"
                         + out.stdout.decode("utf-8", "replace")[-600:] + out.stderr.decode("utf-8", "replace")[-600:])
    if not all(r["ok"] for r in clean["results"]):
        raise SystemExit("깨끗한 코드에서 도메인 규칙 위반 — 작업 폴더가 오염됐거나 규칙이 바뀜")
    for stage in spec.tests(works[0], None):
        r = subprocess.run(stage, cwd=works[0], capture_output=True, env=utf8_env())
        if r.returncode != 0:                                # 깨끗한 코드에서 실패하면 모든 돌연변이를 '잡음'으로 잘못 센다
            raise SystemExit("깨끗한 코드에서 기존 테스트가 실패합니다 — 평가 대상 프로젝트의 requirements 를 설치하세요\n"
                             + r.stdout.decode("utf-8", "replace")[-800:])
    (spec.out / f"{spec.name}_clean.json").write_text(json.dumps({"fingerprint": clean["fingerprint"]}), encoding="utf-8")
    t0 = time.time()

    def worker(i):
        for k, m in enumerate(todo[i::workers]):
            r = run_one(works[i], m, {"tests": spec.tests(works[i], m.file), "invariants": _inv_cmd(spec, works[i])},
                        pristine=pristine)
            with out_path.open("a", encoding="utf-8") as fh:
                fh.write(json.dumps(r, ensure_ascii=False) + "\n")
            print(f"[{i}] {k + 1} {m.id} {m.op} tests={r['tests']} inv={r['invariants']}", flush=True)

    with ThreadPoolExecutor(workers) as ex:
        list(ex.map(worker, range(workers)))
    print(f"걸린 시간 {(time.time() - t0) / 60:.1f}분 (작업 {workers}개 동시)")


def classify(r: dict, clean_fp: str) -> dict:
    try:
        inv = json.loads(r["invariants_out"])
    except (json.JSONDecodeError, KeyError):
        inv = {"results": [], "fingerprint": ""}
    crashed = any(x["code"] == "실행" for x in inv["results"])
    return {"crash": crashed, "silent": inv.get("fingerprint") == clean_fp and not crashed,
            "failed": [x["code"] for x in inv["results"] if not x["ok"]]}


def load(spec: Spec, name: str | None = None) -> list[dict]:
    p = spec.out / f"{name or spec.name}.jsonl"
    return [json.loads(l) for l in p.read_text(encoding="utf-8").splitlines() if l.strip()]


def report(spec: Spec, area: Callable[[dict, Path], str] | None = None, repo: Path | None = None) -> list[dict]:
    rows = load(spec)
    clean_fp = json.loads((spec.out / f"{spec.name}_clean.json").read_text(encoding="utf-8"))["fingerprint"]
    for r in rows:
        r.update(classify(r, clean_fp))
    n = len(rows)
    t, i = (lambda r: r["tests"]), (lambda r: r["invariants"])
    print(f"[{spec.project} 돌연변이] {n}개 (대상 {', '.join(spec.targets)})\n")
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
    if area:
        print("\n■ 규칙을 쓴 범위 / 안 쓴 범위 (결과가 바뀐 것만, 테스트 / 규칙 / 개수)")
        for r in live:
            r["area"] = area(r, repo)
        for a in sorted({r["area"] for r in live}):
            rs = [r for r in live if r["area"] == a]
            print(f"  {a:<12} {sum(map(t, rs)):>3} / {sum(map(i, rs)):>3} / {len(rs)}")
    print("\n■ 파일별 (테스트 / 규칙 / 전체)")
    for f in spec.targets:
        rs = [r for r in rows if r["file"] == f]
        if rs:
            print(f"  {f:<15} {sum(map(t, rs)):>3} / {sum(map(i, rs)):>3} / {len(rs)}")
    who = Counter(c for r in rows if r["invariants"] and not r["tests"] for c in r["failed"])
    print("\n■ 테스트가 놓친 것을 잡은 규칙:", ", ".join(f"{k} {v}" for k, v in who.most_common()) or "없음")
    print("\n■ 결과가 바뀌었는데 둘 다 못 잡은 것 (사람이 볼 것)")
    for r in [r for r in live if not t(r) and not i(r)]:
        print(f"  {r['id']}  {r['op']}")
    from aieval.perf.ledger import Ledger, Run, fingerprint
    meta = json.loads((spec.out / f"{spec.name}_meta.json").read_text(encoding="utf-8"))
    led = Ledger(spec.ledger)
    for label, fn in (("기존 테스트", t), ("도메인 규칙", i)):
        status = led.record(Run(spec.project, f"돌연변이 검출 — {label}", meta["invariants_sha"], "eval",
                                {"killed": sum(map(fn, rows)), "killed_live": sum(map(fn, live)), "live": len(live)}, n,
                                note=f"표본 seed {meta['seed']}, 대상 {meta['target_sha']}",
                                fingerprint=fingerprint([(r["id"], fn(r)) for r in rows])))
        print(f"기록장({label}): {status}")
    return rows


def compare(spec: Spec, a: str, b: str) -> int:
    for x in (a, b):
        if not (spec.out / f"{x}.jsonl").exists():
            print(f"결과 파일이 없습니다: output/mutation/{x}.jsonl — 먼저 --name {x} 로 측정하세요")
            return 1
    ra, rb = ({r["id"]: r for r in load(spec, x)} for x in (a, b))
    common = sorted(set(ra) & set(rb))
    diff = [(i, k, ra[i][k], rb[i][k]) for i in common for k in ("tests", "invariants") if ra[i][k] != rb[i][k]]
    print(f"{a} vs {b}: 공통 {len(common)}개, 판정이 다른 것 {len(diff)}개")
    for d in diff[:20]:
        print("  ", d)
    return len(diff)


def cli(spec_for: Callable[[str], Spec], default_repo: Path, area=None, argv=None) -> int:
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument("--repo", type=Path, default=default_repo)
    ap.add_argument("--n", type=int, default=160)
    ap.add_argument("--workers", type=int, default=max(1, (os.cpu_count() or 2) - 1), help="동시 작업 수 (기본: CPU − 1)")
    ap.add_argument("--name", default=None, help="결과 파일 이름")
    ap.add_argument("--compare", default=None, help="다른 결과 파일과 돌연변이별 판정 비교")
    ap.add_argument("--report", action="store_true")
    args = ap.parse_args(argv)
    spec = spec_for(args.name) if args.name else spec_for(None)
    if args.compare:
        compare(spec, spec.name, args.compare)
    elif args.report:
        report(spec, area, args.repo.resolve())
    else:
        run(spec, args.repo.resolve(), args.n, args.workers)
    return 0
