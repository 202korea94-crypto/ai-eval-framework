"""XBRL 벤치마크의 '어떻게 돌리나' (도메인별 부분) — 사례의 코드로 xbrl-checker 를 실제 데이터에서 돌려 실행 기록을 만든다.

    python benchmarks/xbrl/harness.py [--repo ../xbrl-checker] [--only e21_truncation …]
결과: benchmarks/xbrl/evidence/<사례>.json (줄별 실행 횟수 + 출력 끝부분)

- 임시 폴더에 xbrl-checker 의 코드(app, scripts)를 복사하고 사례 파일로 덮어쓴 뒤 실행 — 원래 저장소·결과는 건드리지 않음
- data/·.arelle_cache 는 읽기만 하므로 연결(symlink), output/recommender 는 복사 (rec_baseline 이 덮어씀)
- E21 계열(arelle_validate 포함): 사례의 arelle_validate 로 3개사 원본·정정본 6개 공시를 실제 Arelle 로 다시 검증한 뒤 compare_validation 실행
"""

from __future__ import annotations

import argparse
import json
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
FACTORY = HERE.parents[1]
U1_CORPS = ("01524093", "00106119", "00120030")       # DL이앤씨·금양·코스모화학 (Arelle 계산 경보가 많은 곳)


def workspace(repo: Path, files: dict[str, str], corps: tuple[str, ...] | None = None) -> Path:
    """corps 를 주면 정정 버전 데이터를 그 회사들로만 한정한다.
    (첫 판은 Arelle 을 3개사만 돌리고 데이터는 16개사 그대로 둬서, 나머지 13개사가 '결과 없음 — 건너뜀'으로 대량 기록됨
     → 그 잡음이 진짜 신호를 가렸다. F2 기록)"""
    tmp = Path(tempfile.mkdtemp(prefix="xbrl_case_"))
    for d in ("app", "scripts"):
        shutil.copytree(repo / d, tmp / d, ignore=shutil.ignore_patterns("__pycache__"))
    (tmp / ".arelle_cache").symlink_to(repo / ".arelle_cache", target_is_directory=True)
    if corps is None:
        (tmp / "data").symlink_to(repo / "data", target_is_directory=True)
    else:
        (tmp / "data").mkdir()
        (tmp / "data" / "raw").symlink_to(repo / "data" / "raw", target_is_directory=True)
        facts = tmp / "data" / "facts"
        (facts / "versions").mkdir(parents=True)
        for p in (repo / "data" / "facts").glob("*.json"):
            (facts / p.name).symlink_to(p)
        for p in (repo / "data" / "facts" / "versions").glob("*.json"):
            if p.name.split("_")[0] in corps:
                (facts / "versions" / p.name).symlink_to(p)
    (tmp / "output").mkdir()
    if (repo / "output" / "recommender").exists():
        shutil.copytree(repo / "output" / "recommender", tmp / "output" / "recommender")
    for rel, text in files.items():
        (tmp / rel).write_text(text, encoding="utf-8")
    return tmp


def traced(tmp: Path, targets: list[str], module: str, *args: str, timeout: int = 1800) -> dict:
    out = tmp / f"trace_{module.replace('.', '_')}_{len(list(tmp.glob('trace_*')))}.json"
    t0 = time.time()
    r = subprocess.run([sys.executable, "-m", "factory.review.trace", str(tmp), json.dumps(targets), str(out), module, *args],
                       cwd=FACTORY, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=timeout,
                       env={"PATH": "/usr/bin:/bin:/usr/local/bin", "PYTHONUTF8": "1", "HOME": str(Path.home())})
    counts = json.loads(out.read_text(encoding="utf-8")) if out.exists() else {}
    return {"cmd": " ".join([module, *args]), "returncode": r.returncode, "seconds": round(time.time() - t0, 1),
            "stdout_tail": "\n".join(r.stdout.strip().splitlines()[-25:]), "stderr_tail": "\n".join(r.stderr.strip().splitlines()[-8:]),
            "counts": counts}


def run_case(repo: Path, case: dict) -> dict:
    tmp = workspace(repo, case["files"], U1_CORPS if "scripts/arelle_validate.py" in case["files"] else None)
    targets = list(case["files"])
    runs = []
    try:
        if "scripts/arelle_validate.py" in case["files"]:
            (tmp / "output" / "u1").mkdir()
            zips = sorted(p for c in U1_CORPS for p in (repo / "data" / "raw").rglob(f"{c}_2025_*.zip"))
            for z in zips:
                runs.append(traced(tmp, targets, "scripts.arelle_validate", str(z), str(tmp / "output" / "u1" / f"{z.stem}.json")))
            runs.append(traced(tmp, targets, "scripts.compare_validation"))
        elif "scripts/rec_report.py" in case["files"]:
            runs.append(traced(tmp, targets, "scripts.rec_report"))
        elif "scripts/rec_baseline.py" in case["files"]:
            runs.append(traced(tmp, targets, "scripts.rec_baseline"))
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    total: dict[str, dict[str, int]] = {}
    for r in runs:                                  # 여러 번 실행(공시마다 Arelle)한 횟수는 더한다
        for f, lines in r.pop("counts").items():
            for line, n in lines.items():
                total.setdefault(f, {})[line] = total.get(f, {}).get(line, 0) + n
    return {"id": case["id"], "runs": runs, "counts": total}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--repo", type=Path, default=FACTORY.parent / "xbrl-checker")
    ap.add_argument("--only", nargs="*")
    args = ap.parse_args(argv)
    repo = args.repo.resolve()
    out_dir = HERE / "evidence"
    out_dir.mkdir(exist_ok=True)
    for p in sorted((HERE / "cases").glob("*.json")):
        case = json.loads(p.read_text(encoding="utf-8"))
        if args.only and case["id"] not in args.only:
            continue
        ev = run_case(repo, case)
        (out_dir / p.name).write_text(json.dumps(ev, ensure_ascii=False, indent=1), encoding="utf-8")
        print(case["id"], [(r["cmd"].split()[0], r["returncode"], r["seconds"]) for r in ev["runs"]][-2:])
    return 0


if __name__ == "__main__":
    sys.exit(main())
