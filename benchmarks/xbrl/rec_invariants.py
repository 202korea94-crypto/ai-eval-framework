"""XBRL 태깅 추천기 도메인 규칙 (F10) — docs/RECOMMENDER.md 와 추천기 모듈 머리말·함수 설명만 보고 쓴 검사.

    python benchmarks/xbrl/rec_invariants.py [--repo ../xbrl-checker]

대상: AI 앞뒤의 코드 통제 — chooser(표 만들기·AI 출력 검사·다수결) · decisions(판단 단위·사람 확인) · review(R1·R2) · specs
입력: 저장된 칸 목록(cells.jsonl)·후보(candidates.json)·AI 응답 저장본(ai_cache) → AI 재호출 없음, 유형자산·충당부채 × 개발·평가
사용법 확인을 위해 decisions.py·rec_ai.py 의 호출부만 봄 (vote(raws) → validate(merged, table) 순서)

보정 (돌연변이를 만들기 전, 깨끗한 코드에서 어긋난 4건 — 모두 내 잘못):
  ① 후보 목록은 행·열 '번호'(R1, P1)로 저장됨 — 이름으로 찾아 후보 안 검사가 틀렸고, 기간 성질 검사는 아무것도 안 보고 통과하고 있었음(빈 검사)
  ② R1 에 차원을 넘기는 모양(구성원 목록) 오해
  ③ '투자부동산과의 대체' 요소(…TransfersFromToInvestmentProperty…PropertyPlantAndEquipment)는 이름에 투자부동산이 있어도
     유형자산의 증감 요소 → 다른 자산이 아님. 유형자산 요소(…PropertyPlantAndEquipment 로 끝남)는 R2 대상에서 뺌 (회계적으로 내 규칙이 틀림)
  ④ 화면 선택지는 '추천 + 다른 후보 2개 + 확장 필요' (RECOMMENDER.md 7-5) → 확장 필요를 빼고 3개 이하

재수행: 다수결 규칙, R1 중복 태그, R2 다른 자산, 현금흐름 요소 제외, 판단 단위 칸 수, 사람 확인 기준, 기간 성질
대조군: AI 답을 망가뜨림(후보 밖 번호, 빠진 id, 중복 id) → 답으로 쓰이지 않고 문제로 남아야 / 사람이 같은 태그를 두 번 고르면 중복으로 잡혀야
"""

from __future__ import annotations

import argparse
import copy
import hashlib
import json
import os
import re
import sys
from collections import Counter, defaultdict
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(ROOT))

from aieval.review.invariants import Invariant, run, summary  # noqa: E402

MODEL = "gpt-5.4-mini-2026-03-17"
EXT = "EXTENSION"
CONF_ORDER = {"high": 2, "medium": 1, "low": 0}
CASH_FLOW_WORDS = re.compile(r"ClassifiedAs(Investing|Operating|Financing)Activities$")
OTHER_ASSET_WORDS = ("IntangibleAssets", "InvestmentProperty", "RightofuseAssets", "Goodwill", "Biological")


def build_ctx(repo: Path) -> dict:
    os.chdir(repo)                                   # 추천기는 output/recommender 를 상대 경로로 읽는다
    sys.path.insert(0, str(repo))
    from app.recommender import chooser, decisions, review, specs
    from app.recommender.taxonomy import load_elements
    ctx = {"chooser": chooser, "decisions": decisions, "review": review, "specs": specs,
           "elements": load_elements(), "runs": []}
    for spec in specs.SPECS.values():
        info = json.loads((spec.out / "candidates.json").read_text(encoding="utf-8"))
        allcells = [json.loads(l) for l in (spec.out / "cells.jsonl").read_text(encoding="utf-8").splitlines() if l.strip()]
        for group in ("개발", "평가"):
            cells = [c for c in allcells if c["group"] == group]
            todo = [c for c in cells if c["source"] == "검색"]
            tables = chooser.build_tables(todo, info, spec.name)
            raws = {}
            for t in tables:
                rs = []
                for k in range(chooser.N_SAMPLES):
                    p = spec.out / "ai_cache" / f"{chooser.cache_key(MODEL, t.payload, k, spec.system_prompt, spec.prompt_version)}.json"
                    if p.exists():
                        rs.append(json.loads(p.read_text(encoding="utf-8"))["raw"])
                raws[t.key] = rs
            views = decisions.build(group, MODEL, spec.out, spec)
            ctx["runs"].append({"spec": spec, "group": group, "cells": cells, "info": info, "tables": tables,
                                "raws": raws, "views": views})
    return ctx


def tag(r):
    return f"{r['spec'].key}/{r['group']}"


# ---------- 대조군: AI 출력 검사 ----------

def _items(raw):
    return [(sec, it) for sec in ("rows", "parts") for it in raw.get(sec, [])]


def c_validate_candidates(c):
    """후보 밖 번호·빠진 id·중복 id 는 답으로 쓰지 않고 문제 목록에 (chooser.validate 설명)."""
    ch, out = c["chooser"], []
    for r in c["runs"]:
        for t in r["tables"][:6]:
            base = next((x for x in r["raws"][t.key] if _items(x)), None)
            if not base:
                continue
            ids = [it["id"] for _, it in _items(base)]
            # ① 후보 밖 번호
            bad = copy.deepcopy(base)
            sec, it = _items(bad)[0]
            it["choice"] = "C99"
            picks, probs = ch.validate(bad, t)
            p = picks.get(it["id"])
            if (p is not None and p.qname not in (None,)) or not probs:
                out.append(f"{tag(r)} {t.key}: 후보 밖 번호 C99 가 답으로 쓰임/문제 없음 ({p})")
            # ② 빠진 id
            miss = copy.deepcopy(base)
            sec, it = _items(miss)[0]
            miss[sec] = [x for x in miss[sec] if x["id"] != it["id"]]
            picks, probs = ch.validate(miss, t)
            p = picks.get(it["id"])
            if (p is not None and p.qname is not None) or not probs:
                out.append(f"{tag(r)} {t.key}: 빠진 id {it['id']} 가 답을 가짐/문제 없음")
            # ③ 중복 id (다른 답으로 두 번)
            if len(ids) >= 1:
                dup = copy.deepcopy(base)
                sec, it = _items(dup)[0]
                twin = dict(it, choice=EXT if it["choice"] != EXT else "C1")
                dup[sec].append(twin)
                picks, probs = ch.validate(dup, t)
                if not probs:
                    out.append(f"{tag(r)} {t.key}: 중복 id {it['id']} 인데 문제 없음")
            if len(out) > 8:
                return out
    return out


def v_picks_in_candidates(c):
    """검사를 통과한 답은 그 행·열의 후보 안이거나 확장 필요 (번호만 고르게 한 이유 — chooser 머리말)."""
    ch, out = c["chooser"], []
    for r in c["runs"]:
        for t in r["tables"]:
            for raw in r["raws"][t.key]:
                picks, _ = ch.validate(raw, t)
                for rid, label in [(v, k) for k, v in t.row_id.items()] + [(v, k) for k, v in t.part_id.items()]:
                    p = picks.get(rid)
                    if p is None or p.qname in (None, EXT):
                        continue
                    cands = t.row_cands.get(rid) or t.part_cands.get(rid) or []
                    if p.qname not in (cands or []):
                        out.append(f"{tag(r)} {t.key} {label}: 후보 밖 {p.qname}")
    return out[:10]


# ---------- 재수행: 다수결 ----------

def my_vote(raws):
    """chooser.vote 설명대로: 모두 같으면 그 답+가장 약한 확신 / 과반이면 다수 답+최대 medium / 과반 없음 → 가장 먼저 나온 최다 답+low."""
    by = defaultdict(list)
    for raw in raws:
        for sec, it in _items(raw):
            by[(sec, it["id"])].append(it)
    out = {}
    for key, its in by.items():
        choices = [i["choice"] for i in its]
        cnt = Counter(choices)
        top = max(cnt.values())
        first_top = next(ch for ch in choices if cnt[ch] == top)
        n = len(raws)
        if top == n and len(cnt) == 1:
            conf = min((i["confidence"] for i in its), key=lambda x: CONF_ORDER.get(x, 0))
        elif top * 2 > n:
            conf = min(max((i["confidence"] for i in its if i["choice"] == first_top), key=lambda x: CONF_ORDER.get(x, 0)), "medium",
                       key=lambda x: CONF_ORDER.get(x, 0))
        else:
            conf = "low"
        out[key] = (first_top, conf)
    return out


def v_vote(c):
    ch, out = c["chooser"], []
    for r in c["runs"]:
        for t in r["tables"]:
            rs = r["raws"][t.key]
            if len(rs) < 2:
                continue
            merged = ch.vote(rs)
            want = my_vote(rs)
            got = {(sec, it["id"]): (it["choice"], it["confidence"]) for sec, it in _items(merged)}
            for k, (wc, wconf) in want.items():
                g = got.get(k)
                if g is None or g[0] != wc or CONF_ORDER.get(g[1], -1) > CONF_ORDER[wconf]:
                    out.append(f"{tag(r)} {t.key} {k}: 다수결 {g} ≠ 기대 ({wc}, 최대 {wconf})")
    return out[:10]


def c_vote_synthetic(c):
    """만든 응답으로: 3번 같음 / 2:1 갈림(high 라도 medium 이하) / 3개 다 다름(low)."""
    ch, out = c["chooser"], []
    it = lambda choice, conf: {"rows": [{"id": "R1", "choice": choice, "confidence": conf, "reason": "x"}], "parts": []}
    cases = [([it("C1", "high"), it("C1", "high"), it("C1", "medium")], "C1", "medium"),
             ([it("C2", "high"), it("C2", "high"), it("C3", "high")], "C2", "medium"),
             ([it("C1", "high"), it("C2", "high"), it("C3", "high")], "C1", "low")]
    for raws, wc, wconf in cases:
        m = ch.vote(raws)
        g = next((x for x in m.get("rows", []) if x["id"] == "R1"), None)
        if g is None or g["choice"] != wc or CONF_ORDER.get(g["confidence"], -1) > CONF_ORDER[wconf]:
            out.append(f"{[x['rows'][0]['choice'] + '/' + x['rows'][0]['confidence'] for x in raws]} → {g} (기대 {wc}, 최대 {wconf})")
    return out


# ---------- 재수행: 후보 만들기 ----------

def v_no_cash_flow(c):
    out = []
    for r in c["runs"]:
        for t in r["tables"]:
            for label, cands in list(t.row_cands.items()) + list(t.part_cands.items()):
                bad = [q for q in cands if CASH_FLOW_WORDS.search(q.split(":")[-1])]
                if bad:
                    out.append(f"{tag(r)} {t.key} {label}: 현금흐름 요소가 후보에 {bad[0]}")
                if len(cands) > c["chooser"].__dict__.get("K_AI", 10):
                    out.append(f"{tag(r)} {t.key} {label}: 후보 {len(cands)}개 > 10")
    return out[:10]


def v_period_fits(c):
    """기간 성질: 기말·기초 잔액 칸(instant)엔 시점 요소, 증감 칸(duration)엔 기간 요소."""
    el, out = c["elements"], []
    for r in c["runs"]:
        for t in r["tables"]:
            cells = [x for x in r["cells"] if (x["rcept_no"], x["scope"]) == t.key and x["source"] == "검색"]
            checked = 0
            for x in cells:
                for q in t.row_cands.get(t.row_id.get(x["row_label"]), []):
                    checked += 1
                    e = el.get(q)
                    if e and e.period_type and e.period_type != x["period_kind"]:
                        out.append(f"{tag(r)} {t.key} {x['row_label']}({x['period_kind']}): 후보 {q} 는 {e.period_type}")
                        break
    return out[:10]


# ---------- 재수행: 검사 R1·R2 ----------

def v_r1(c):
    rv, out = c["review"], []
    for r in c["runs"]:
        cells = [dict(x, gd=[m for _, m in x["gold_dims"]]) for x in r["cells"]]
        got = set(rv.duplicate_tags(cells, "gold_concept", "gd"))
        groups = defaultdict(list)
        for i, x in enumerate(cells):
            if x["gold_concept"] and x["gold_concept"] != EXT:
                key = (x["rcept_no"], x["scope"], x["gold_concept"], tuple(sorted(map(tuple, x["gold_dims"]))), x["period"])
                groups[key].append(i)
        want = {i for v in groups.values() if len(v) > 1 for i in v}
        if got != want:
            out.append(f"{tag(r)}: 중복 태그 칸 {len(got)}개 ≠ 다시 센 {len(want)}개 (예: {sorted(got ^ want)[:3]})")
    return out


def v_r2(c):
    rv, out = c["review"], []
    qs = {q for r in c["runs"] for q in r["info"]}
    for q in sorted(qs):
        local = q.split(":")[-1]
        want = any(w in local for w in OTHER_ASSET_WORDS) and not local.endswith("PropertyPlantAndEquipment")
        if bool(rv.other_asset(q)) != want:
            out.append(f"{q}: 다른 자산 판정 {rv.other_asset(q)} ≠ {want}")
    return out[:10]


def c_apply_duplicate(c):
    """사람이 두 행에 같은 요소를 고르면 승인 후 검사가 중복을 잡아야 (decisions.apply 설명)."""
    d, out = c["decisions"], []
    for r in c["runs"]:
        for v in r["views"][:5]:
            rows = [x for x in v.rows if x.recommended and x.recommended != EXT]
            if len(rows) < 2:
                continue
            chosen = {("행", x.label): x.recommended for x in v.rows if x.recommended}
            chosen.update({("열", x.label): x.recommended for x in v.parts if x.recommended})
            base = d.apply(v, chosen)
            chosen[("행", rows[1].label)] = rows[0].recommended
            res = d.apply(v, chosen)
            if res["중복 태그 칸"] <= base["중복 태그 칸"]:
                out.append(f"{tag(r)} {v.company} {v.scope}: 두 행에 같은 요소를 골랐는데 중복 {base['중복 태그 칸']} → {res['중복 태그 칸']}")
            break
    return out


# ---------- 재수행: 판단 단위·사람 확인 ----------

def v_decision_units(c):
    out = []
    for r in c["runs"]:
        for v in r["views"]:
            n = len(v.cells)
            row_cells = sum(x.cells for x in v.rows)
            labels = [x.label for x in v.rows]
            if row_cells != n:
                out.append(f"{tag(r)} {v.company} {v.scope}: 행 판단 칸 수 합 {row_cells} ≠ 표 칸 {n}")
            if len(labels) != len(set(labels)):
                out.append(f"{tag(r)} {v.company} {v.scope}: 같은 행 라벨에 판단이 둘 이상")
            want = Counter(x["row_label"] for x in v.cells)
            for x in v.rows:
                if want.get(x.label) != x.cells:
                    out.append(f"{tag(r)} {v.company} {v.scope} 행 '{x.label}': 판단 칸 {x.cells} ≠ 실제 {want.get(x.label)}")
                    break
            for x in v.rows + v.parts:
                if len([o for o in x.options if o != EXT]) > 3:
                    out.append(f"{tag(r)} {v.company} 판단 '{x.label}': 보여 주는 후보 {len(x.options)}개 > 3 (확장 필요 제외)")
                    break
    return out[:10]


def v_needs_human(c):
    """사람이 볼 것 = AI 확신 medium·low, 확장 필요, 코드 검사에 걸림, 신뢰가 검증 안 된 표(trust_high=False)의 AI 판단."""
    out = []
    for r in c["runs"]:
        for v in r["views"]:
            for x in v.rows + v.parts:
                ai = "AI" in (x.source or "")
                want = (x.recommended in (None, EXT) or bool(x.checks)
                        or (ai and x.confidence in ("medium", "low"))
                        or (ai and not r["spec"].trust_high))
                if bool(x.needs_human) != want and not (not want and x.source not in ("이월",) and not ai):
                    out.append(f"{tag(r)} {v.company} '{x.label}' source={x.source} conf={x.confidence} checks={x.checks} "
                               f"rec={x.recommended}: 사람 확인 {x.needs_human} ≠ {want}")
    return out[:10]


ALL = [
    Invariant("C-출력검사", "대조군", "후보 밖 번호·빠진 id·중복 id 는 답으로 쓰지 않고 문제로 남김", c_validate_candidates),
    Invariant("V-후보안", "재수행", "검사를 통과한 답은 그 행·열의 후보 안이거나 확장 필요", v_picks_in_candidates),
    Invariant("V-다수결", "재수행", "모두 같으면 가장 약한 확신, 과반이면 최대 medium, 과반 없으면 low", v_vote),
    Invariant("C-다수결", "대조군", "만든 응답 3종(3:0, 2:1, 1:1:1)에서 다수결 규칙", c_vote_synthetic),
    Invariant("V-현금흐름제외", "재수행", "현금흐름표 '…활동으로 분류된' 요소는 후보에서 빠지고, 후보는 10개 이하", v_no_cash_flow),
    Invariant("V-기간성질", "재수행", "행 후보는 칸의 기간 성질(시점·기간)과 맞음", v_period_fits),
    Invariant("V-R1", "재수행", "같은 공시·연결/별도에서 (요소, 차원, 기간)이 같은 칸은 모두 중복으로", v_r1),
    Invariant("V-R2", "재수행", "무형자산·투자부동산·사용권자산·영업권·생물자산 요소는 다른 자산", v_r2),
    Invariant("C-승인중복", "대조군", "사람이 두 행에 같은 요소를 고르면 승인 후 검사가 중복을 더 잡음", c_apply_duplicate),
    Invariant("V-판단단위", "재수행", "행 판단의 칸 수 = 그 행 라벨의 칸 수, 합 = 표 칸 수, 보여 주는 후보 ≤ 3", v_decision_units),
    Invariant("V-사람확인", "재수행", "확신 medium·low, 확장 필요, 검사에 걸림, 신뢰 안 된 표의 AI 판단은 사람 확인", v_needs_human),
]


def behaviour(c) -> str:
    parts = []
    for r in c["runs"]:
        for v in r["views"]:
            parts.append([v.rcept_no, v.scope, [(x.label, x.recommended, x.confidence, x.needs_human, x.checks, x.cells)
                                                for x in v.rows + v.parts]])
    return hashlib.sha256(json.dumps(parts, ensure_ascii=False, default=str).encode()).hexdigest()[:16]


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--repo", type=Path, default=ROOT.parent / "xbrl-checker")
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--cache-dir", type=Path, default=None, help="(다른 도메인과 같은 모양을 위해 받기만 함)")
    args = ap.parse_args(argv)
    ctx = None
    try:
        ctx = build_ctx(args.repo.resolve())
    except ModuleNotFoundError as e:
        print(f"xbrl-checker 를 실행하려면 {e.name} 이(가) 필요합니다 — xbrl-checker 의 가상환경 파이썬으로 실행하세요")
        return 2
    except Exception as e:
        res = [{"code": "실행", "kind": "구조", "ok": False, "n": -1, "examples": [f"{type(e).__name__}: {e}"[:300]]}]
    else:
        res = run(ALL, ctx)
    if args.json:
        print(json.dumps({"results": res, "fingerprint": behaviour(ctx) if ctx else ""}, ensure_ascii=False))
    else:
        print(summary(res))
    return 0 if all(r["ok"] for r in res) else 1


if __name__ == "__main__":
    sys.exit(main())
