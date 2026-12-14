"""실제·사람이 정한 버그로 테스트·도메인 규칙 재기 (F14) — F3·F1 에서 AI 만 쟀던 버그 사례를 테스트·규칙에도 똑같이 넣는다.

    python -m aieval.review.realbugs --domain jet  --repo ../jet-assistant     # jet-assistant 가상환경 파이썬으로
    python -m aieval.review.realbugs --domain xbrl --repo ../xbrl-checker      # xbrl-checker 가상환경 파이썬으로
    python -m aieval.review.realbugs --report                                  # 저장된 결과 표 (AI 결과와 나란히)

왜: F8~F13 은 세 방법을 '기계 돌연변이'로만 비교했다. 돌연변이는 AI 에 유리했다 (84~90% vs F3 57%).
    'AI 가 놓친 실제 버그를 테스트·규칙이 메우나'는 아직 확인 안 됨 → 같은 사례로 잰다. AI 비용 없음.

공정성
- 사례 파일을 그대로 덮어쓰지 않는다: 깨끗한 사례 → 버그 사례의 '차이'만 지금 코드에 적용 (그 사이 고친 다른 코드가 되돌아가지 않게)
  차이를 정확히 한 곳에 적용 못 하면 그 사례는 빼고 알린다
- 깨끗한 코드에서 테스트 통과·규칙 위반 0 을 먼저 확인 (실패하면 모든 사례를 '잡음'으로 잘못 셈)
- 판정은 돌연변이와 같음: 종료 코드 0 = 못 잡음
"""

from __future__ import annotations

import argparse
import difflib
import importlib.util
import io
import json
import re
import shutil
import subprocess
import sys
import tokenize
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from aieval.review.mutate import utf8_env  # noqa: E402

# 도메인 → (돌연변이 설정 파일, 도메인 규칙이 보는 파일)
DOMAINS = {
    "jet": ("mutation.py", {"jet_rules.py", "integrity.py", "masking.py", "ledger_data.py"}),
    "xbrl": ("rec_mutation.py", {"app/recommender/chooser.py", "app/recommender/decisions.py",
                                  "app/recommender/review.py", "app/recommender/specs.py"}),
}


# 버그를 고친 커밋에서 함께 추가된 테스트 (git log -S 로 확인) — 이 테스트가 잡은 것은 '답을 보고 만든 검사'라 따로 센다
REGRESSION = {
    "j1_export_unreviewed": "04fc7e3 test_unreviewed_or_unfixed_drafts_are_not_exported",
    "j3_topics_contained": "f0569b3 test_to_topics_merges_overlapping_topics",
    "j4_criteria_leak": "1d3a634 test_q3_payload_has_no_criteria_or_narrative_judgment",
    "e20_extension_scoring": "6652383 test_report_right_accepts_carried_company_extension",
}


def load_spec(domain: str):
    p = ROOT / "benchmarks" / domain / DOMAINS[domain][0]
    sp = importlib.util.spec_from_file_location(f"{domain}_spec", p)
    mod = importlib.util.module_from_spec(sp)
    sp.loader.exec_module(mod)
    return mod.spec(f"{domain}_realbugs")


def cases(domain: str) -> tuple[list[dict], dict[str, str]]:
    allc = [json.loads(p.read_text(encoding="utf-8")) for p in sorted((ROOT / "benchmarks" / domain / "cases").glob("*.json"))]
    clean = {}
    for c in allc:
        if c["kind"] == "clean":
            clean.update(c["files"])
    return [c for c in allc if c["kind"] != "clean"], clean


def _code(line: str) -> str:
    """줄의 코드 부분만 (끝의 주석·공백 제거). 버그를 고친 뒤 그 줄에 '왜 고쳤나' 주석을 단 경우가 있어서."""
    try:                                    # 파이썬 문법으로 주석 토큰만 뺀다 (주석 안에 따옴표가 있어도 정확)
        toks = list(tokenize.generate_tokens(io.StringIO(line.strip() + "\n").readline))
        cut = next((t.start[1] for t in toks if t.type == tokenize.COMMENT), None)
        return (line.strip()[:cut] if cut is not None else line.strip()).rstrip()
    except (tokenize.TokenError, IndentationError, SyntaxError):   # 여러 줄 문자열 조각 등은 그대로 비교
        return line.strip()


def apply_diff(current: str, base: str, bug: str, ctx: int = 2) -> str | None:
    """base → bug 의 바뀐 덩어리를 current 에 옮긴다.
    1차: 덩어리(앞뒤 ctx 줄 포함)가 current 에 글자 그대로 정확히 한 번 있어야 한다.
    2차: 안 되면 주석을 뺀 코드 부분으로 바뀐 줄(넣기만 한 덩어리는 바로 앞 줄)을 찾는다 — 역시 정확히 한 곳이어야 한다.
         이때 current 의 그 줄에 붙은 '고친 이유' 주석은 함께 사라진다 (버그가 있던 때엔 없던 주석)."""
    a, b = base.splitlines(keepends=True), bug.splitlines(keepends=True)
    cur = current.splitlines(keepends=True)
    ops = [op for op in difflib.SequenceMatcher(None, a, b, autojunk=False).get_opcodes() if op[0] != "equal"]
    for tag, i1, i2, j1, j2 in reversed(ops):
        lo, hi = max(0, i1 - ctx), min(len(a), i2 + ctx)
        old, new = "".join(a[lo:hi]), "".join(a[lo:i1] + b[j1:j2] + a[i2:hi])
        text = "".join(cur)
        if text.count(old) == 1:
            cur = text.replace(old, new).splitlines(keepends=True)
            continue
        key = [_code(l) for l in (a[i1:i2] if i2 > i1 else a[i1 - 1:i1])]
        if not key or not all(key):
            return None
        hits = [k for k in range(len(cur) - len(key) + 1) if [_code(l) for l in cur[k:k + len(key)]] == key]
        if len(hits) != 1:
            return None
        k = hits[0]
        if i2 > i1:
            cur = cur[:k] + b[j1:j2] + cur[k + len(key):]
        else:
            cur = cur[:k + 1] + b[j1:j2] + cur[k + 1:]
    return "".join(cur)


def _inv_cmd(spec, work: Path) -> list[str]:
    return [sys.executable, str(spec.invariants), "--repo", str(work), "--json", "--cache-dir", str(spec.out / "cache")]


def _check(cmd_stages, work: Path) -> tuple[bool, str]:
    stages = cmd_stages if cmd_stages and isinstance(cmd_stages[0], list) else [cmd_stages]
    for stage in stages:
        try:
            r = subprocess.run(stage, cwd=work, env=utf8_env(), capture_output=True, timeout=600)
        except subprocess.TimeoutExpired:
            return True, "시간 초과"
        if r.returncode != 0:
            return True, (r.stdout + r.stderr).decode("utf-8", "replace")[-1500:]
    return False, ""


def run(domain: str, repo: Path) -> int:
    spec = load_spec(domain)
    bugs, clean = cases(domain)
    work = spec.out / f"{domain}_realbugs_work"
    # 지우지 않고 덮어쓴다 (삭제가 막힌 환경이 있음). 손대는 파일은 사례마다 원본으로 되돌리고, 깨끗한 코드 확인을 먼저 한다
    shutil.copytree(repo, work, ignore=shutil.ignore_patterns(*spec.ignore), dirs_exist_ok=True)
    touched = sorted({f for c in bugs for f in c["files"]})
    pristine = {f: (work / f).read_bytes() for f in touched}

    caught, text = _check(_inv_cmd(spec, work), work)
    if caught:
        raise SystemExit("깨끗한 코드에서 도메인 규칙이 실패합니다:\n" + text)
    caught, text = _check(spec.tests(work, None), work)
    if caught:
        raise SystemExit("깨끗한 코드에서 기존 테스트가 실패합니다 — 이 프로젝트의 가상환경 파이썬으로 돌리세요\n" + text)

    rows, skipped = [], []
    for c in bugs:
        for f, data in pristine.items():
            (work / f).write_bytes(data)
        patched = {}
        for f, bug_src in c["files"].items():
            cur = pristine[f].decode("utf-8")
            new = apply_diff(cur, clean.get(f, cur), bug_src)
            if new is None or new == cur:
                break
            patched[f] = new
        if len(patched) != len(c["files"]):
            skipped.append(c["id"])
            continue
        for f, src in patched.items():
            (work / f).write_text(src, encoding="utf-8")
        shutil.rmtree(work / "__pycache__", ignore_errors=True)
        t, t_out = _check(spec.tests(work, None), work)
        i, i_out = _check(_inv_cmd(spec, work), work)
        in_scope = any(f in DOMAINS[domain][1] for f in c["files"])
        rows.append({"id": c["id"], "origin": c["origin"], "files": list(c["files"]), "rules_scope": in_scope,
                     "tests": t, "invariants": i, "tests_out": t_out[-600:], "invariants_out": i_out[-600:]})
        print(f"{c['id']:<26} {c['origin']:<6} 규칙범위={'예' if in_scope else '밖':<2} 테스트={t!s:<5} 규칙={i}", flush=True)
    for f, data in pristine.items():
        (work / f).write_bytes(data)
    (ROOT / "benchmarks" / domain / "realbugs.json").write_text(
        json.dumps({"domain": domain, "skipped": skipped, "rows": rows}, ensure_ascii=False, indent=1), encoding="utf-8")
    if skipped:
        print(f"\n차이를 지금 코드에 정확히 적용하지 못해 뺀 사례: {skipped}")
    report([domain])
    return 0


def _ai(domain: str) -> dict[str, int]:
    """F1·F3 저장본에서 사례별 AI(gpt-5.4, 지침 v1) 결과: 3번 중 이유가 맞은 횟수."""
    p = ROOT / "benchmarks" / domain / "adjudication.json"          # JET F3: 이유 판정
    if p.exists():
        return json.loads(p.read_text(encoding="utf-8"))["strict"].get("gpt-5.4-2026-03-05", {}).get("v1", {})
    p = ROOT / "benchmarks" / domain / "results.json"                # XBRL F1: 줄 채점 (F3 에서 이유로 다시 읽어도 같은 결론)
    if p.exists():
        rows = json.loads(p.read_text(encoding="utf-8"))["summary"].get("gpt-5.4-2026-03-05", {}).get("rows", [])
        return {r["id"]: r["hits"] for r in rows}
    return {}


def report(domains=("jet", "xbrl")) -> None:
    print("\n[F14] 실제·사람이 정한 버그 — 테스트·규칙 (AI 는 F1·F3 저장본)")
    for d in domains:
        p = ROOT / "benchmarks" / d / "realbugs.json"
        if not p.exists():
            continue
        data = json.loads(p.read_text(encoding="utf-8"))
        ai = _ai(d)
        print(f"\n■ {d}")
        for r in data["rows"]:
            a = ai.get(r["id"])
            print(f"  {r['id']:<26} {r['origin']:<6} 테스트 {('O(회귀)' if r['id'] in REGRESSION else 'O') if r['tests'] else '·':<6}  규칙 {'O' if r['invariants'] else ('·' if r['rules_scope'] else '범위밖')}"
                  + (f"  AI {a}/3" if a is not None else ""))
        rows = data["rows"]
        print(f"  버그를 알기 전부터 있던 테스트로 잡음 {sum(r['tests'] and r['id'] not in REGRESSION for r in rows)}/{len(rows)}"
              f" (고칠 때 추가한 회귀 테스트 {sum(r['tests'] and r['id'] in REGRESSION for r in rows)})")
        print(f"  테스트 {sum(r['tests'] for r in rows)}/{len(rows)} · 규칙 {sum(r['invariants'] for r in rows)}/{len(rows)}"
              f" · 둘 중 하나 {sum(r['tests'] or r['invariants'] for r in rows)}/{len(rows)}")


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--domain", choices=list(DOMAINS))
    ap.add_argument("--repo", type=Path)
    ap.add_argument("--report", action="store_true")
    a = ap.parse_args(argv)
    if a.report or not a.domain:
        report()
        return 0
    return run(a.domain, a.repo.resolve())


if __name__ == "__main__":
    sys.exit(main())
