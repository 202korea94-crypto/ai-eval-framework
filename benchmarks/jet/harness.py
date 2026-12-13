"""JET 벤치마크의 '어떻게 돌리나' — 사례 코드로 jet-assistant 를 임시 폴더에서 실제로 돌려 실행 기록을 만든다.

    python benchmarks/jet/harness.py [--repo ../jet-assistant] [--only j1_export_unreviewed …]
결과: benchmarks/jet/evidence/<사례>.json

- 선별·대사·평가 파일(jet_rules / integrity / evaluate): `python evaluate.py --data data_test2`
- 질의·검토·이름 가리기 파일(inquiry_drafter / review_view / masking): driver.py (가짜 AI 로 질의 → 검토표 → 회사 발송 파일)
- 원래 저장소·결과는 건드리지 않음. API 호출 없음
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
PIPELINE = {"jet_rules.py", "integrity.py", "evaluate.py"}


def workspace(repo: Path, files: dict[str, str]) -> Path:
    tmp = Path(tempfile.mkdtemp(prefix="jet_case_"))
    for p in repo.glob("*.py"):
        shutil.copy(p, tmp / p.name)
    shutil.copytree(repo / "tests", tmp / "tests", ignore=shutil.ignore_patterns("__pycache__"))
    for d in ("data", "data_test", "data_test2"):
        if (repo / d).exists():
            (tmp / d).symlink_to(repo / d, target_is_directory=True)
    shutil.copy(HERE / "driver.py", tmp / "_bench_driver.py")
    for rel, text in files.items():
        (tmp / rel).write_text(text, encoding="utf-8")
    return tmp


def excerpt(text: str, head: int = 30, tail: int = 15) -> str:
    """출력의 앞 30줄 + 끝 15줄. evaluate.py 는 요약 숫자를 앞에, 전표 목록을 뒤에 찍는다 (끝만 남기면 요약이 잘림)."""
    lines = text.strip().splitlines()
    if len(lines) <= head + tail:
        return "\n".join(lines)
    return "\n".join(lines[:head] + [f"… ({len(lines) - head - tail}줄 생략) …"] + lines[-tail:])


def traced(tmp: Path, targets: list[str], module: str, *args: str) -> dict:
    out = tmp / f"trace_{module}.json"
    t0 = time.time()
    r = subprocess.run([sys.executable, "-m", "factory.review.trace", str(tmp), json.dumps(targets), str(out), module, *args],
                       cwd=FACTORY, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=1800,
                       env={"PATH": "/usr/bin:/bin:/usr/local/bin", "PYTHONUTF8": "1", "HOME": str(Path.home())})
    counts = json.loads(out.read_text(encoding="utf-8")) if out.exists() else {}
    shown = module if module != "_bench_driver" else "driver (가짜 AI 로 질의 → 검토표 → 회사 발송)"
    return {"cmd": " ".join([shown, *args]), "returncode": r.returncode, "seconds": round(time.time() - t0, 1),
            "stdout_tail": excerpt(r.stdout), "stderr_tail": "\n".join(r.stderr.strip().splitlines()[-8:]),
            "counts": counts}


def run_case(repo: Path, case: dict) -> dict:
    tmp = workspace(repo, case["files"])
    targets = list(case["files"])
    try:
        if set(targets) & PIPELINE:
            run = traced(tmp, targets, "evaluate", "--data", "data_test2")
        else:
            run = traced(tmp, targets, "_bench_driver")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    counts = run.pop("counts")
    return {"id": case["id"], "runs": [run], "counts": counts}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--repo", type=Path, default=FACTORY.parent / "jet-assistant")
    ap.add_argument("--only", nargs="*")
    args = ap.parse_args(argv)
    out_dir = HERE / "evidence"
    out_dir.mkdir(exist_ok=True)
    for p in sorted((HERE / "cases").glob("*.json")):
        case = json.loads(p.read_text(encoding="utf-8"))
        if args.only and case["id"] not in args.only:
            continue
        ev = run_case(args.repo.resolve(), case)
        (out_dir / p.name).write_text(json.dumps(ev, ensure_ascii=False, indent=1), encoding="utf-8")
        r = ev["runs"][0]
        print(case["id"], r["returncode"], r["seconds"], "|", (r["stdout_tail"].splitlines() or [""])[-1][:80], "|", r["stderr_tail"][-120:])
    return 0


if __name__ == "__main__":
    sys.exit(main())
