"""계약서 규칙 버전별 재판정 — 같은 AI 답변에 검증 규칙 v3·v4·v5·v6 을 각각 적용한다. AI 를 다시 부르지 않는다.

    python benchmarks/contract/revalidate.py [--repo ../contract-to-action]

왜: contract-to-action 은 규칙을 바꿀 때마다 그때의 데이터셋만 재판정했다 (test 는 v3·v4·v5, dev 는 v3·v6, test2 는 v5).
    같은 데이터셋에서 모든 버전을 나란히 놓아야 짝지은 비교가 된다. 특히 test2 는 v4·v5 를 만든 뒤 새로 뽑은 데이터라
    v3 → v5·v6 비교가 '평가 데이터를 보고 고친' 오염이 없는 유일한 비교다.

방법: 각 버전의 renewal_rules.py·common.py 를 git 기록에서 꺼내(`git show`) 임시 폴더에서 불러온다.
      계약서 저장소에는 아무것도 쓰지 않는다 (바이트코드도 만들지 않음).
검증: 원래 프로젝트가 저장한 결과 파일이 있는 조합은 판정이 한 건도 다르지 않아야 한다 → 다르면 멈춘다.
"""

from __future__ import annotations

import argparse
import csv
import importlib.util
import json
import subprocess
import sys
import tempfile
from datetime import date
from pathlib import Path

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]

VERSIONS = {"v3": "b638fa1", "v4": "d4ca9c2", "v5": "59101d7", "v6": "12b9a76"}
SOURCE = {s: f"renewal_eval_{s}_r2.csv" for s in ("dev", "test", "test2")}     # r2 프롬프트의 AI 답변 (세트마다 1회)
SAVED = {("test", "v3"): "renewal_eval_test_r2.csv", ("test", "v4"): "renewal_eval_test_r2_rulesv4.csv",
         ("test", "v5"): "renewal_eval_test_r2_rulesv5.csv", ("dev", "v3"): "renewal_eval_dev_r2_rulesv3.csv",
         ("dev", "v6"): "renewal_eval_dev_r2_rulesv6.csv", ("test2", "v5"): "renewal_eval_test2_r2.csv"}
EVAL_TODAY = date(2026, 11, 20)      # 원래 프로젝트와 같은 기준일 (판정에는 영향 없음)
OUT = ROOT / "output" / "contract"


def load_module(name: str, path: Path, folder: Path):
    """folder 의 common.py 를 쓰도록 import 경로를 잠시 바꿔 불러온다 (버전마다 common 이 다를 수 있음)."""
    for m in ("common", "renewal_rules"):
        sys.modules.pop(m, None)
    sys.path.insert(0, str(folder))
    try:
        spec = importlib.util.spec_from_file_location(name, path)
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        return mod
    finally:
        sys.path.remove(str(folder))


def rules_at(repo: Path, commit: str, tmp: Path):
    folder = tmp / commit
    folder.mkdir()
    for f in ("common.py", "renewal_rules.py"):
        text = subprocess.run(["git", "-C", str(repo), "show", f"{commit}:{f}"], capture_output=True, check=True).stdout
        (folder / f).write_bytes(text)
    return load_module(f"rules_{commit}", folder / "renewal_rules.py", folder)


def extraction_from_row(row: dict) -> dict:
    """저장된 CSV 한 줄 → AI 추출 결과 (contract-to-action renewal_evaluate.extraction_from_row 와 같은 규칙)."""
    def json_or(v, default):
        try:
            return json.loads(v) if v else default
        except json.JSONDecodeError:
            return default

    def int_or_none(v):
        try:
            return int(v)
        except (TypeError, ValueError):
            return None

    return {"auto_renewal": {"True": True, "False": False, "": None}.get(row["pred_renewal"], row["pred_renewal"]),
            "expiration_date": row["pred_expiration_date"] or None,
            "term_length": json_or(row.get("pred_term_length"), None),
            "term_start_text": row.get("pred_term_start_text", ""),
            "term_start_date": row.get("pred_term_start_date") or None,
            "notice_days": int_or_none(row["pred_notice_days"]),
            "expiration_evidence": json_or(row.get("expiration_evidence"), []),
            "renewal_evidence": json_or(row.get("renewal_evidence"), []),
            "start_evidence": json_or(row.get("start_evidence"), [])}


def judge(sample: dict, result: dict) -> dict:
    """한 계약의 판정 → 평가에 쓰는 값만 (채점 정의는 contract-to-action score() 와 같음)."""
    gold = sample["gold"]
    status = result["status"]
    false_accept = status == "READY" and (not gold["has_renewal"] or
                                          (gold["notice_days"] is not None and result["notice_days"] != gold["notice_days"]))
    needs = result.get("needs") or ([] if status != "NEEDS_INPUT" else ["term_start_date"])   # v3 이전엔 needs 없음 = 기산일
    return {"contract": sample["contract"], "gold_renewal": gold["has_renewal"], "status": status, "needs": " ".join(needs),
            "false_accept": false_accept, "missed_task": gold["has_renewal"] and status == "NOT_APPLICABLE",
            "errors": " / ".join(result.get("errors") or [])}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--repo", type=Path, default=ROOT.parent / "contract-to-action")
    args = ap.parse_args(argv)
    repo = args.repo.resolve()
    head = load_module("ctr_common", repo / "common.py", repo)          # 데이터셋 분리는 지금 코드 기준 (세트 구성은 바뀐 적 없음)
    sets = head.split_renewal_sets(head.load_cuad())
    OUT.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory() as t:
        rules = {v: rules_at(repo, c, Path(t)) for v, c in VERSIONS.items()}
        for s, src in SOURCE.items():
            with open(repo / src, encoding="utf-8-sig", newline="") as fh:
                saved = {r["contract"]: r for r in csv.DictReader(fh)}
            samples = [x for x in sets[s] if x["contract"] in saved]
            for v, mod in rules.items():
                rows = [judge(x, mod.validate_renewal(extraction_from_row(saved[x["contract"]]), x["context"], today=EVAL_TODAY))
                        for x in samples]
                check = ""
                if (s, v) in SAVED:
                    with open(repo / SAVED[(s, v)], encoding="utf-8-sig", newline="") as fh:
                        orig = {r["contract"]: r["status"] for r in csv.DictReader(fh)}
                    diff = [r["contract"] for r in rows if orig.get(r["contract"]) != r["status"]]
                    if diff:
                        raise SystemExit(f"{s} {v}: 원래 결과와 판정이 다른 계약 {len(diff)}건 — 재현 실패: {diff[:3]}")
                    check = f" · 원래 결과({SAVED[(s, v)]})와 {len(rows)}건 모두 일치"
                with open(OUT / f"{s}_{v}.csv", "w", encoding="utf-8-sig", newline="") as fh:
                    w = csv.DictWriter(fh, fieldnames=list(rows[0]))
                    w.writeheader()
                    w.writerows(rows)
                print(f"{s:<5} {v}: {len(rows)}건{check}")
    print(f"저장: {OUT.relative_to(ROOT)}/")
    return 0


if __name__ == "__main__":
    sys.exit(main())
