"""AI 검토자를 돌연변이로 재기 (F8) — 테스트·도메인 규칙과 '같은 버그 묶음'에서 세 방법을 비교한다.

    python -m aieval.review.mutant_review --domain jet --repo ../jet-assistant          # 표본 25개, AI 비용 발생
    python -m aieval.review.mutant_review --domain contract --repo ../contract-to-action
    python -m aieval.review.mutant_review --domain xbrl --repo ../xbrl-checker --n 72   # F11: 추천기 살아남은 돌연변이 전부
    python -m aieval.review.mutant_review --report                                     # 두 도메인 표 (저장본만)

왜: F3 은 AI 를 '실제·사람이 정한 버그 7개'로, F6·F7 은 테스트·규칙을 '기계가 만든 돌연변이'로 쟀다. 버그 묶음이 달라 비교할 수 없었다.
    여기서는 F6·F7 의 돌연변이 중 '결과가 실제로 바뀐 것'에서 무작위로 뽑아 AI 에게도 똑같이 보여 준다.

공정성
- AI 는 비튼 파일 전체를 본다. 어디를 바꿨는지는 모른다 (F1~F3 과 같은 '코드 읽고 버그 찾기', 지침 review.v1 그대로)
- 주석·문서 문장은 원본 그대로 둔다 → 돌연변이를 원본 '글자'에 직접 적용 (ast.unparse 결과를 쓰면 주석이 사라져 AI 에게 불리)
  적용 결과가 기계 돌연변이와 같은 구조인지 AST 로 확인하고, 다르면 그 돌연변이는 뺀다 (개수를 알림)
- 채점: 비튼 줄 ±tol 을 high·medium 으로 짚으면 잡음. 단 깨끗한 원본에서도 같은 줄(±1)을 이미 지적했으면 '원래 있던 지적'이라 뺀다
- 이유 판정: 잡음으로 센 지적을 사람이(이번엔 Claude 가, 사용자 확인 권장) 읽고 바뀐 코드를 맞게 설명했는지 확인 → LOG 에 기록
"""

from __future__ import annotations

import argparse
import ast
import importlib.util
import json
import random
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from aieval.review.campaign import classify  # noqa: E402
from aieval.review.mutate import _sites, file_hash  # noqa: E402
from aieval.review.reviewer import PROMPT_VERSION, review  # noqa: E402

MODEL = "gpt-5.4-2026-03-05"
CACHE = ROOT / "output" / "cache" / "review"
SEVERE = ("high", "medium")


# ---------- 돌연변이를 원본 글자에 적용 ----------

def _offset(lines: list[str], line: int, col: int) -> int:
    """(1부터 줄, 0부터 열 — AST 는 UTF-8 바이트 기준) → 원본 문자열 위치."""
    head = sum(len(l) for l in lines[:line - 1])
    return head + len(lines[line - 1].encode("utf-8")[:col].decode("utf-8", "replace"))


def text_mutant(src: str, k: int, target: str | None = None) -> str | None:
    """원본 src 의 k 번째 돌연변이 자리를 글자 단위로 바꾼다 (주석·줄 번호 보존). 못 바꾸면 None.
    target: 기계가 만든 돌연변이 소스. 주면 여러 후보 자리 중 구조가 같은 쪽을 고른다."""
    tree = ast.parse(src)
    node, desc, _ = list(_sites(tree))[k]
    lines = src.splitlines(keepends=True)
    pos = lambda n, end=False: _offset(lines, n.end_lineno, n.end_col_offset) if end else _offset(lines, n.lineno, n.col_offset)

    def swap_in_gap(a: int, b: int, old: str, new: str) -> str | None:
        gap = src[a:b]
        import re
        pat = {"and": r"\band\b", "or": r"\bor\b", "not in": r"\bnot\s+in\b", "in": r"(?<!not )\bin\b"}.get(old, re.escape(old))
        found = list(re.finditer(pat, gap))
        if old in ("<", ">"):                                 # '<' 찾기가 '<=' 안에 걸리지 않게
            found = [f for f in found if gap[f.end():f.end() + 1] != "=" and gap[f.start() - 1:f.start()] not in ("<", ">", "=")]
        if old == "-":                                        # 음수 부호가 아닌 이항 연산자만
            found = found[-1:] if found else []
        if len(found) != 1:
            return None
        f = found[0]
        return src[:a] + gap[:f.start()] + new + gap[f.end():] + src[b:]

    if isinstance(node, ast.Compare):
        old, new = desc.split(" → ")
        # 몇 번째 비교 연산자인지: desc 만으로는 모름 → 각 자리에서 시도해 AST 가 맞는 것을 고른다
        # (예전엔 첫 성공 자리를 바로 돌려줘서 '1 <= x <= n' 의 뒤쪽 <= 돌연변이가 앞쪽으로 바뀌었음 — F11 에서 1건 제외된 원인)
        parts = [node.left] + node.comparators
        outs = [o for j in range(len(node.ops)) if (o := swap_in_gap(pos(parts[j], True), pos(parts[j + 1]), old, new))]
        if target is not None:
            outs = [o for o in outs if same_structure(o, target)]
        return outs[0] if outs else None
    if isinstance(node, ast.BoolOp):
        import re
        old, new = desc.split(" → ")
        out = src
        for j in range(len(node.values) - 1, 0, -1):          # 뒤에서부터 바꿔야 앞쪽 위치가 안 밀림
            a, b = pos(node.values[j - 1], True), pos(node.values[j])
            gap = out[a:b]
            m = list(re.finditer(rf"\b{old}\b", gap))
            if len(m) != 1:
                return None
            out = out[:a] + gap[:m[0].start()] + new + gap[m[0].end():] + out[b:]
        return out
    if isinstance(node, ast.BinOp):
        old, new = desc.split(" → ")
        return swap_in_gap(pos(node.left, True), pos(node.right), old, new)
    if isinstance(node, ast.Constant):
        a, b = pos(node), pos(node, True)
        old_v, new_v = desc.split(" → ")
        if node.lineno != node.end_lineno:
            return None
        return src[:a] + new_v + src[b:]
    if isinstance(node, ast.UnaryOp):                         # not 제거
        a, b = pos(node), pos(node.operand)
        import re
        if not re.fullmatch(r"not\s*\(?\s*", src[a:b]) and not re.fullmatch(r"not\s+", src[a:b]):
            return None
        keep = "(" if "(" in src[a:b] else ""
        return src[:a] + keep + src[b:]
    return None


def same_structure(a: str, b: str) -> bool:
    try:
        return ast.dump(ast.parse(a)) == ast.dump(ast.parse(b))
    except SyntaxError:
        return False


# ---------- 표본·검토·채점 ----------

# 도메인 → 돌연변이 설정 파일. XBRL 은 검사기(F1~F5)와 추천기(F10)가 한 폴더에 있어 추천기 쪽 파일 이름이 다르다.
SPEC_FILES = {"jet": "mutation.py", "contract": "mutation.py", "xbrl": "rec_mutation.py"}


def load_spec(domain: str):
    p = ROOT / "benchmarks" / domain / SPEC_FILES[domain]
    sp = importlib.util.spec_from_file_location(f"{domain}_mutation", p)
    mod = importlib.util.module_from_spec(sp)
    sp.loader.exec_module(mod)
    return mod.spec()


def live_rows(spec) -> list[dict]:
    rows = [json.loads(l) for l in (spec.out / f"{spec.name}.jsonl").read_text(encoding="utf-8").splitlines() if l.strip()]
    fp = json.loads((spec.out / f"{spec.name}_clean.json").read_text(encoding="utf-8"))["fingerprint"]
    out = []
    for r in rows:
        c = classify(r, fp)
        if not c["crash"] and not c["silent"]:
            out.append(r)
    return out


def near(findings, file, line, tol):
    return [f for f in findings if f.get("severity") in SEVERE and f.get("file") == file
            and abs(int(f.get("line", -99)) - line) <= tol]


def run(domain: str, repo: Path, n: int, model: str, seed: int = 0, tol: int = 3, workers: int = 8, sample: int = 0) -> int:
    """sample: 같은 입력을 몇 번째로 물었나 (0 = F8 저장본). 응답 저장 열쇠에 들어가 회차마다 새로 묻는다 (F9 흔들림)."""
    spec = load_spec(domain)
    meta = json.loads((spec.out / f"{spec.name}_meta.json").read_text(encoding="utf-8"))
    for t, h in meta["target_sha"].items():
        if file_hash(repo / t) != h:
            raise SystemExit(f"{t} 가 돌연변이를 만든 버전과 다릅니다 — 같은 버전의 저장소로 돌리세요")
    context = json.loads((ROOT / "benchmarks" / domain / "meta.json").read_text(encoding="utf-8"))["context"]
    live = live_rows(spec)
    chosen = sorted(random.Random(seed).sample(live, min(n, len(live))), key=lambda r: r["id"])

    from aieval.settings import get_settings
    s = get_settings()
    if not s.has_openai_key():
        raise SystemExit("OpenAI 키가 없습니다 (.env 의 OPENAI_API_KEY)")
    from openai import OpenAI
    client = OpenAI(api_key=s.openai_api_key.get_secret_value(), timeout=300, max_retries=2)

    clean = {}
    usage = {"input": 0, "output": 0}
    for f in sorted({r["file"] for r in chosen}):
        res = review(client, model, {f: (repo / f).read_text(encoding="utf-8")}, context, CACHE, sample=sample)
        clean[f] = res
        for k in usage:
            usage[k] += 0 if res.get("cached") else res.get("usage", {}).get(k, 0)
    rows, skipped, jobs = [], [], []
    from aieval.review.mutate import mutants
    machine_by_file = {f: {m.id: m for m in mutants(repo / f, f)} for f in {r["file"] for r in chosen}}
    for r in chosen:
        src = (repo / r["file"]).read_text(encoding="utf-8")
        machine = machine_by_file[r["file"]][r["id"]].source
        text = text_mutant(src, int(r["id"].rsplit(":", 1)[1]), machine)
        if text is None or not same_structure(text, machine):
            skipped.append(r["id"])
        else:
            jobs.append((r, text))
    from concurrent.futures import ThreadPoolExecutor
    with ThreadPoolExecutor(workers) as ex:                     # API 호출은 기다리는 시간이 대부분 → 동시에 보냄
        results = list(ex.map(lambda j: review(client, model, {j[0]["file"]: j[1]}, context, CACHE, sample=sample), jobs))
    for (r, _), res in zip(jobs, results):
        for kk in usage:
            usage[kk] += 0 if res.get("cached") else res.get("usage", {}).get(kk, 0)
        hits = near(res["findings"], r["file"], r["line"], tol)
        # 깨끗한 원본에도 '같은 줄 ±1'에 지적이 있으면 원래 있던 지적 → 뺀다.
        # (±tol 로 넓게 보면 몇 줄 떨어진 다른 문제 때문에 정답을 빼게 됨 — F8 첫 채점에서 3건 겪음)
        clean_lines = [int(c.get("line", -99)) for c in clean[r["file"]]["findings"] if c.get("severity") in SEVERE
                       and c.get("file") == r["file"]]
        new_hits = [h for h in hits if not any(abs(int(h.get("line", -99)) - cl) <= 1 for cl in clean_lines)]
        before = [h for h in hits if h not in new_hits]
        rows.append({"id": r["id"], "op": r["op"], "tests": r["tests"], "invariants": r["invariants"],
                     "ai": bool(new_hits), "ai_raw": bool(hits), "pre_existing": bool(before) and not new_hits,
                     "error": res.get("error"), "ai_findings": [{k2: h[k2] for k2 in ("line", "severity", "title", "explanation")} for h in hits]})
        print(f"{r['id']:<28} {r['op']:<10} 테스트={r['tests']!s:<5} 규칙={r['invariants']!s:<5} AI={rows[-1]['ai']}"
              + (" (원래 있던 지적)" if before and not new_hits else "") + (f" 오류 {res['error']}" if res.get("error") else ""), flush=True)
    out = ROOT / "benchmarks" / domain / ("mutant_review.json" if sample == 0 else f"mutant_review_s{sample}.json")
    out.write_text(json.dumps({"model": model, "prompt_version": PROMPT_VERSION, "seed": seed, "n": n, "tol": tol, "sample": sample,
                               "skipped": skipped, "usage_new": usage, "rows": rows}, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"\n글자 단위 적용이 안 된 돌연변이 {len(skipped)}개 제외: {skipped}")
    print(f"새 호출 토큰: 입력 {usage['input']:,} / 출력 {usage['output']:,}")
    report([domain])
    return 0


def report(domains=("jet", "contract")) -> None:
    allrows = []
    print(f"\n[F8] 같은 돌연변이 묶음에서 세 방법 (결과가 실제로 바뀐 돌연변이 표본)")
    for d in domains:
        p = ROOT / "benchmarks" / d / "mutant_review.json"
        if not p.exists():
            continue
        data = json.loads(p.read_text(encoding="utf-8"))
        rows = [r for r in data["rows"] if not r.get("error")]
        allrows += rows
        _table(d, rows, data)
    if len(domains) > 1 and allrows:
        _table("합계", allrows, None)


def _table(name, rows, data):
    n = len(rows)
    if not n:
        return
    c = lambda f: sum(1 for r in rows if f(r))
    t, i, a = (lambda r: r["tests"]), (lambda r: r["invariants"]), (lambda r: r["ai"])
    extra = f" · 모델 {data['model']} · 제외 {len(data['skipped'])}개 · 원래 있던 지적이라 뺀 것 {c(lambda r: r['ai_raw'] and not r['ai'])}개" if data else ""
    print(f"\n■ {name} ({n}개){extra}")
    print(f"  기존 테스트 {c(t)} ({c(t) / n:.0%}) · 도메인 규칙 {c(i)} ({c(i) / n:.0%}) · AI 검토자 {c(a)} ({c(a) / n:.0%})")
    print(f"  테스트+규칙 {c(lambda r: t(r) or i(r))} ({c(lambda r: t(r) or i(r)) / n:.0%}) · 셋 다 합치면 {c(lambda r: t(r) or i(r) or a(r))} ({c(lambda r: t(r) or i(r) or a(r)) / n:.0%})")
    print(f"  AI 만 잡은 것 {c(lambda r: a(r) and not t(r) and not i(r))} · 아무도 못 잡은 것 {c(lambda r: not (t(r) or i(r) or a(r)))}")
    gap = c(lambda r: not (t(r) or i(r)))
    if gap:   # 이 실험의 핵심 질문: 테스트·규칙의 빈틈을 AI 가 메우나
        print(f"  테스트·규칙이 놓친 {gap}개 중 AI 가 잡은 것 {c(lambda r: a(r) and not (t(r) or i(r)))}")


def stability(domains=("jet", "contract")) -> None:
    """F9: 같은 돌연변이를 여러 번 물었을 때 AI 판정이 얼마나 흔들리나. 테스트·규칙은 결정적이라 흔들리지 않는다."""
    allk = []
    print("\n[F9] AI 검토자 흔들림 — 같은 돌연변이를 회차마다 다시 물음")
    for d in domains:
        files = sorted(f for f in (ROOT / "benchmarks" / d).glob("mutant_review*.json") if "rescore" not in f.name)
        runs = [json.loads(f.read_text(encoding="utf-8")) for f in files]
        runs = sorted(runs, key=lambda x: x.get("sample", 0))
        if len(runs) < 2:
            continue
        by = [{r["id"]: r for r in x["rows"] if not r.get("error")} for x in runs]
        failed = [x.get("sample", 0) for x, b in zip(runs, by) if len(b) < len(x["rows"])]
        if failed:                                   # API 실패가 섞인 회차는 빼고 알린다 (조용한 누락 금지)
            print(f"\n■ {d}: 회차 {failed} 에 API 실패가 있어 제외 — 다시 돌리면 실패한 것만 채워짐")
            by = [b for x, b in zip(runs, by) if x.get("sample", 0) not in failed]
        if len(by) < 2:
            continue
        ids = sorted(set.intersection(*(set(b) for b in by)))
        k = {i: sum(b[i]["ai"] for b in by) for i in ids}
        R = len(by)
        allk += [(d, i, k[i], R, by[0][i]) for i in ids]
        per = [sum(b[i]["ai"] for i in ids) / len(ids) for b in by]
        maj = sum(k[i] * 2 > R for i in ids) / len(ids)
        print(f"\n■ {d} ({len(ids)}개 × {R}회)")
        print("  회차별 재현율: " + " · ".join(f"{p:.0%}" for p in per) + f"  → 폭 {(max(per) - min(per)) * 100:.0f}%p · 다수결 {maj:.0%}")
        print(f"  {R}번 다 잡음 {sum(v == R for v in k.values())} · 가끔 잡음 {sum(0 < v < R for v in k.values())} · 한 번도 못 잡음 {sum(v == 0 for v in k.values())}")
        for i in ids:
            if 0 < k[i] < R:
                print(f"    가끔: {i} {by[0][i]['op']} ({k[i]}/{R})")
    if allk:
        n = len(allk)
        R = allk[0][3]
        always = sum(v == R for _, _, v, _, _ in allk)
        print(f"\n■ 합계 {n}개: 매번 잡음 {always} ({always / n:.0%}) · 가끔 {sum(0 < v < R for _, _, v, _, _ in allk)} · 한 번도 못 잡음 {sum(v == 0 for _, _, v, _, _ in allk)}")
        t = sum(r["tests"] for *_, r in allk)
        i = sum(r["invariants"] for *_, r in allk)
        both = sum(r["tests"] or r["invariants"] for *_, r in allk)
        print(f"  비교: 기존 테스트 {t} · 도메인 규칙 {i} · 테스트+규칙 {both} (늘 같은 결과)")
        print(f"  '매번 잡는' AI + 테스트 + 규칙: {sum((v == R) or r['tests'] or r['invariants'] for _, _, v, R, r in allk)} / {n}")


class _NoAPI:
    """다시 채점은 저장된 응답만 쓴다 — 저장본이 없으면 API 를 부르지 않고 실패하게 한다."""
    def __getattr__(self, name):
        raise RuntimeError("저장된 응답 없음 (다시 채점은 API 를 부르지 않음)")


def rescore(domain: str, repo: Path, tol: int = 1) -> dict:
    """F13: '원래 있던 지적'을 원본 검토 1회가 아니라 저장된 모든 회차의 합집합으로 정해 다시 채점 (API 비용 0).
    왜: F12 에서 원본 검토도 회차마다 바뀌어, 같은 지적이 어떤 회차엔 빠지고 어떤 회차엔 점수에 들어갔다 (점수 12%p 출렁임).
    합집합 기준은 회차마다 같은 기준을 쓰고, AI 에 더 엄격한 쪽 (한 번이라도 원본에서 지적한 줄이면 뺀다)."""
    spec = load_spec(domain)
    meta = json.loads((spec.out / f"{spec.name}_meta.json").read_text(encoding="utf-8"))
    for t, h in meta["target_sha"].items():
        if file_hash(repo / t) != h:
            raise SystemExit(f"{t} 가 돌연변이를 만든 버전과 다릅니다")
    context = json.loads((ROOT / "benchmarks" / domain / "meta.json").read_text(encoding="utf-8"))["context"]
    runs = sorted((json.loads(f.read_text(encoding="utf-8")) for f in (ROOT / "benchmarks" / domain).glob("mutant_review*.json")
                   if "rescore" not in f.name), key=lambda x: x.get("sample", 0))
    files = sorted({r["id"].rsplit(":", 2)[0] for r in runs[0]["rows"]})
    clean_lines = {}
    for f in files:
        lines = set()
        for x in runs:
            res = review(_NoAPI(), x["model"], {f: (repo / f).read_text(encoding="utf-8")}, context, CACHE, sample=x.get("sample", 0))
            if res.get("error") or not res.get("cached"):
                raise SystemExit(f"{f} 회차 {x.get('sample', 0)} 원본 검토 저장본 없음 — 다시 채점 중단")
            lines |= {int(c.get("line", -99)) for c in res["findings"] if c.get("severity") in SEVERE and c.get("file") == f}
        clean_lines[f] = lines
    out = {"domain": domain, "samples": [x.get("sample", 0) for x in runs], "rows": {}}
    for x in runs:
        for r in x["rows"]:
            if r.get("error"):
                continue
            f = r["id"].rsplit(":", 2)[0]
            new = [h for h in r["ai_findings"] if not any(abs(int(h["line"]) - cl) <= tol for cl in clean_lines[f])]
            d = out["rows"].setdefault(r["id"], {"tests": r["tests"], "invariants": r["invariants"], "old": [], "new": [], "raw": []})
            d["old"].append(r["ai"]); d["new"].append(bool(new)); d["raw"].append(r["ai_raw"])
    (ROOT / "benchmarks" / domain / "mutant_review_rescore.json").write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    return out


def rescore_report(results: list[dict]) -> None:
    print("\n[F13] 다시 채점 — '원래 있던 지적' = 원본 검토 모든 회차의 합집합 (API 비용 0)")
    allr = []
    for res in results:
        rows = list(res["rows"].values())
        allr += rows
        _rescore_table(res["domain"], rows)
    if len(results) > 1:
        _rescore_table("합계", allr)


def _rescore_table(name, rows):
    n, R = len(rows), len(rows[0]["new"])
    c = lambda f: sum(1 for r in rows if f(r))
    per = lambda k: " · ".join(f"{sum(r[k][j] for r in rows) / n:.0%}" for j in range(R))
    tr = lambda r: r["tests"] or r["invariants"]
    print(f"\n■ {name} ({n}개 × {R}회)")
    print(f"  회차별 AI — 예전 채점 {per('old')}  →  새 채점 {per('new')}")
    print(f"  매번 잡음 — 예전 {c(lambda r: all(r['old']))} ({c(lambda r: all(r['old'])) / n:.0%}) → 새 {c(lambda r: all(r['new']))} ({c(lambda r: all(r['new'])) / n:.0%})"
          f" · 가끔 {c(lambda r: any(r['new']) and not all(r['new']))} · 한 번도 {c(lambda r: not any(r['new']))}")
    print(f"  1회차(F8·F11 기준) 셋 다 합치면: 예전 {c(lambda r: tr(r) or r['old'][0])} → 새 {c(lambda r: tr(r) or r['new'][0])} / {n}"
          f" · '매번 잡는' AI + 테스트 + 규칙: {c(lambda r: tr(r) or all(r['new']))} / {n}")
    gap = [r for r in rows if not tr(r)]
    if gap:
        print(f"  테스트·규칙이 놓친 {len(gap)}개: 새 채점 매번 {sum(all(r['new']) for r in gap)} · 한 번 이상 {sum(any(r['new']) for r in gap)}")


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--domain", choices=list(SPEC_FILES))
    ap.add_argument("--repo", type=Path)
    ap.add_argument("--n", type=int, default=25)
    ap.add_argument("--model", default=MODEL)
    ap.add_argument("--workers", type=int, default=8, help="동시 API 호출 수")
    ap.add_argument("--sample", type=int, default=0, help="몇 번째 물음인가 (0 = F8, 1·2 = F9 흔들림)")
    ap.add_argument("--stability", action="store_true", help="회차별 결과 비교 (저장본만)")
    ap.add_argument("--report", action="store_true")
    args = ap.parse_args(argv)
    if args.stability:
        stability()
        return 0
    if args.report or not args.domain:
        report()
        return 0
    return run(args.domain, args.repo.resolve(), args.n, args.model, workers=args.workers, sample=args.sample)


if __name__ == "__main__":
    sys.exit(main())
