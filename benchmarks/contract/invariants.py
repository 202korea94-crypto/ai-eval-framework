"""계약서 도메인 규칙 — README 설계 원칙·renewal_rules/task_store 머리말(판정 기준·가정 1~4·통제 규칙 1~5)만 보고 쓴 검사.

    python benchmarks/contract/invariants.py [--repo ../contract-to-action]

입력: 세 데이터셋(dev 25·test 50·test2 50)의 저장된 AI 답변(r2) + CUAD 원문 → 검증 규칙을 실제로 돌림. AI 재호출 없음
재수행: 통지기한 = 만료일 − 통지기간(일·주·월), 만료일 = 기산일 + 기간(기준 A 응당일 전날 / B 응당일), READY 의 근거는 원문 그대로
구조  : READY 면 오류·입력 필요 없음, 해당 없음(NOT_APPLICABLE)은 AI가 명확히 '아님'이고 원문에 자동갱신 표현이 없을 때만
대조군: READY 건의 답을 일부러 망가뜨림(통지일수 +1, 근거 한 글자, 만료일 +1일, 자동갱신 불분명/거짓) → READY 가 아니어야 함
        담당자 입력(기산일·6주) → 다시 계산한 기한과 같아야 함
        DB 통제 1~5: 코드로도, SQL 로 직접 써도 막혀야 함
사용법 확인을 위해 task_store.decide 코드를 열어 봄 (결정 값 'APPROVED'/'REJECTED', 실패 시 ApprovalError)

보정 (돌연변이를 만들기 전, 깨끗한 코드에서 어긋난 2건 — 모두 내 잘못):
  만료일 출처 '계산 (기산일 계약서 명시)'에도 '명시'가 들어 있어 계산 건을 명시 건으로 잘못 분류 → '계산'이 없을 때만 명시로 봄
  자동갱신 표현 목록의 'evergreen' 이 회사 이름(Evergreen Gateway)에 걸림 → 목록에서 뺌
"""

from __future__ import annotations

import argparse
import calendar
import copy
import csv
import hashlib
import json
import os
import pickle
import re
import sqlite3
import sys
import tempfile
from datetime import date, timedelta
from pathlib import Path

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(ROOT))

from aieval.review.invariants import Invariant, run, summary  # noqa: E402

TODAY = date(2026, 11, 20)
SETS = {"dev": "renewal_eval_dev_r2.csv", "test": "renewal_eval_test_r2.csv", "test2": "renewal_eval_test2_r2.csv"}


# ---------- 독립 계산 (가정 1~4 를 내가 다시 구현) ----------

def add_months(d: date, months: int):
    y, m = divmod(d.month - 1 + months, 12)
    y, m = d.year + y, m + 1
    last = calendar.monthrange(y, m)[1]
    return date(y, m, min(d.day, last)), d.day > last


def term_end(start: date, term: dict, convention: str) -> date:
    v, unit = int(term["value"]), str(term["unit"]).lower().rstrip("s") + "s"
    if unit == "days":
        anniv, clamped = start + timedelta(days=v), False
    else:
        anniv, clamped = add_months(start, v * (12 if unit == "years" else 1))
    if convention == "B":
        return anniv
    return anniv if clamped else anniv - timedelta(days=1)      # A: 응당일 전날, 응당일이 없으면 그 달 말일


def deadline(exp: date, period: dict) -> date:
    v, unit = int(period["value"]), period["unit"]
    if unit == "days":
        return exp - timedelta(days=v)
    if unit == "weeks":
        return exp - timedelta(days=7 * v)
    return add_months(exp, -v)[0]


def iso(v):
    try:
        return date.fromisoformat(str(v)) if v else None
    except ValueError:
        return None


def squash(s: str) -> str:
    return re.sub(r"\s+", " ", str(s)).strip()


RENEWAL_WORDS = re.compile(r"automatic(?:ally)?\s+(?:be\s+)?renew|auto-?renew|renew(?:ed|s)?\s+automatically", re.I)


# ---------- 준비 ----------

def extraction_from_row(row: dict) -> dict:
    def j(v, d):
        try:
            return json.loads(v) if v else d
        except json.JSONDecodeError:
            return d
    try:
        nd = int(row["pred_notice_days"])
    except (TypeError, ValueError):
        nd = None
    return {"auto_renewal": {"True": True, "False": False, "": None}.get(row["pred_renewal"], row["pred_renewal"]),
            "expiration_date": row["pred_expiration_date"] or None, "term_length": j(row.get("pred_term_length"), None),
            "term_start_text": row.get("pred_term_start_text", ""), "term_start_date": row.get("pred_term_start_date") or None,
            "notice_days": nd, "expiration_evidence": j(row.get("expiration_evidence"), []),
            "renewal_evidence": j(row.get("renewal_evidence"), []), "start_evidence": j(row.get("start_evidence"), [])}


def build_ctx(repo: Path, cache_dir: Path | None = None) -> dict:
    sys.path.insert(0, str(repo))
    import common
    import renewal_rules as rr
    import task_store
    cases = None
    if cache_dir is not None:                                   # CUAD 읽기·세트 나누기 저장. 열쇠 = common.py + CSV 지문
        h = hashlib.sha256((repo / "common.py").read_bytes() + b"".join((repo / f).read_bytes() for f in SETS.values())).hexdigest()[:16]
        cache = Path(cache_dir) / f"contract_cases_{h}.pkl"
        if cache.exists():
            cases = pickle.loads(cache.read_bytes())
    if cases is None:
        sets = common.split_renewal_sets(common.load_cuad())
        cases = []
        for s, f in SETS.items():
            with open(repo / f, encoding="utf-8-sig", newline="") as fh:
                saved = {r["contract"]: r for r in csv.DictReader(fh)}
            cases += [{"set": s, "contract": x["contract"], "text": x["context"], "ext": extraction_from_row(saved[x["contract"]])}
                      for x in sets[s] if x["contract"] in saved]
        if cache_dir is not None:
            Path(cache_dir).mkdir(parents=True, exist_ok=True)
            tmp = cache.with_suffix(f".{os.getpid()}.tmp")
            tmp.write_bytes(pickle.dumps(cases))
            os.replace(tmp, cache)
    validate = lambda ext, text, **kw: rr.validate_renewal(ext, text, today=TODAY, **kw)
    for c in cases:
        c["res"] = validate(c["ext"], c["text"])
    return {"cases": cases, "validate": validate, "store": task_store}


def ready(c):
    return [x for x in c["cases"] if x["res"]["status"] == "READY"]


def tag(x):
    return f"{x['set']}:{x['contract'][:28]}"


# ---------- 재수행 ----------

def v_status(c):
    out = []
    for x in c["cases"]:
        r = x["res"]
        if r["status"] not in ("READY", "NEEDS_INPUT", "BLOCKED", "NOT_APPLICABLE"):
            out.append(f"{tag(x)} 모르는 판정 {r['status']}")
        if r["status"] == "READY" and (r["errors"] or r["needs"] or not r["notice_deadline"] or not r["expiration_date"]):
            out.append(f"{tag(x)} READY 인데 오류·입력 필요·기한 빠짐")
    return out


def v_deadline(c):
    out = []
    for x in c["cases"]:
        r = x["res"]
        exp, dl = iso(r["expiration_date"]), iso(r["notice_deadline"])
        if dl and exp and r.get("notice_period"):
            want = deadline(exp, r["notice_period"])
            if dl != want:
                out.append(f"{tag(x)} 통지기한 {dl} ≠ {exp} − {r['notice_period']} = {want}")
    return out


def v_expiration(c):
    out = []
    for x in c["cases"]:
        r, e = x["res"], x["ext"]
        exp, src = iso(r["expiration_date"]), r.get("expiration_source") or ""
        if not exp:
            continue
        if "명시" in src and "계산" not in src and exp != iso(e["expiration_date"]):
            out.append(f"{tag(x)} 계약서 명시인데 만료일 {exp} ≠ AI 값 {e['expiration_date']}")
        if "계산" in src and iso(e.get("term_start_date")) and e.get("term_length"):
            want = term_end(iso(e["term_start_date"]), e["term_length"], r.get("term_convention") or "A")
            if exp != want:
                out.append(f"{tag(x)} 계산 만료일 {exp} ≠ {e['term_start_date']} + {e['term_length']} = {want}")
    return out


def v_evidence(c):
    out = []
    for x in ready(c):
        text = squash(x["text"])
        for k in ("expiration_evidence", "renewal_evidence", "start_evidence"):
            ev = x["ext"].get(k) or []
            for s in ([ev] if isinstance(ev, str) else ev):
                if s and squash(s) not in text:
                    out.append(f"{tag(x)} READY 인데 {k} 가 원문에 없음: {s[:50]}")
        nd = x["res"]["notice_days"]
        if "계약서" in (x["res"].get("notice_source") or "") and nd:
            ev = " ".join(x["ext"].get("renewal_evidence") or [])
            if not re.search(rf"(?<!\d){nd}(?!\d)", ev):
                out.append(f"{tag(x)} READY 인데 통지일수 {nd} 가 근거 문장에 숫자로 없음")
    return out


def v_not_applicable(c):
    out = []
    for x in c["cases"]:
        if x["res"]["status"] != "NOT_APPLICABLE":
            continue
        if x["ext"]["auto_renewal"] is not False:
            out.append(f"{tag(x)} AI 답이 명확한 '아님'이 아닌데 해당 없음 ({x['ext']['auto_renewal']!r})")
        m = RENEWAL_WORDS.search(x["text"])
        if m:
            out.append(f"{tag(x)} 원문에 자동갱신 표현 '{m.group(0)}' 이 있는데 해당 없음")
    return out


# ---------- 대조군: 답을 망가뜨리기 ----------

def perturb(c, name, fn, bad_status=("READY",)):
    out = []
    for x in ready(c):
        e = copy.deepcopy(x["ext"])
        if fn(e, x) is False:
            continue
        st = c["validate"](e, x["text"])["status"]
        if st in bad_status:
            out.append(f"{tag(x)} {name} 인데 {st}")
    return out


def c_notice_plus(c):
    def f(e, x):
        if e["notice_days"] is None:
            return False
        e["notice_days"] += 1
    return perturb(c, "통지일수 +1", f)


def c_evidence_char(c):
    def f(e, x):
        ev = e["renewal_evidence"]
        if not ev:
            return False
        s = ev[0] if isinstance(ev, list) else ev
        i = next((k for k, ch in enumerate(s) if ch.isalpha()), None)
        if i is None:
            return False
        s = s[:i] + ("X" if s[i] != "X" else "Y") + s[i + 1:]
        e["renewal_evidence"] = [s] + (ev[1:] if isinstance(ev, list) else [])
    return perturb(c, "근거 문장 한 글자 바꿈", f)


def c_expiration_shift(c):
    def f(e, x):
        d = iso(e["expiration_date"])
        src = x["res"].get("expiration_source") or ""
        if not d or "명시" not in src or "계산" in src:
            return False
        e["expiration_date"] = (d + timedelta(days=1)).isoformat()
    return perturb(c, "만료일 +1일", f)


def c_unclear(c):
    def f(e, x):
        e["auto_renewal"] = None
    return perturb(c, "자동갱신 여부 불분명", f, bad_status=("READY", "NOT_APPLICABLE"))


def c_false_with_words(c):
    def f(e, x):
        if not RENEWAL_WORDS.search(x["text"]):
            return False
        e["auto_renewal"] = False
    return perturb(c, "AI 가 '아님'이라 했지만 원문에 자동갱신 표현", f, bad_status=("READY", "NOT_APPLICABLE"))


def c_out_of_range(c):
    out = []
    for n in (0, 366, -5):
        out += perturb(c, f"통지일수 {n}", lambda e, x, n=n: e.__setitem__("notice_days", n))
    return out


# ---------- 대조군: 담당자 입력 ----------

def h_inputs(c):
    out, start, weeks = [], date(2027, 1, 1), {"value": 6, "unit": "weeks"}
    for x in c["cases"]:
        r = x["res"]
        if r["status"] != "NEEDS_INPUT":
            continue
        kw = {}
        if "term_start_date" in r["needs"]:
            kw["start_date_input"] = start
        if "notice_period" in r["needs"]:
            kw["notice_input"] = weeks
        if not kw:
            continue
        r2 = c["validate"](x["ext"], x["text"], **kw)
        if any(k in r2["needs"] for k in ("term_start_date",) if "start_date_input" in kw) or \
           ("notice_input" in kw and "notice_period" in r2["needs"]):
            out.append(f"{tag(x)} 입력했는데 같은 입력을 또 요구")
        exp, dl = iso(r2["expiration_date"]), iso(r2["notice_deadline"])
        if "start_date_input" in kw and exp and x["ext"].get("term_length"):
            for conv in ("A", "B"):
                r3 = c["validate"](x["ext"], x["text"], convention=conv, **kw) if conv == "B" else r2
                want = term_end(start, x["ext"]["term_length"], conv)
                if iso(r3["expiration_date"]) != want:
                    out.append(f"{tag(x)} 기산일 입력 기준 {conv}: 만료일 {r3['expiration_date']} ≠ {want}")
        if "notice_input" in kw and exp and dl and dl != exp - timedelta(days=42):
            out.append(f"{tag(x)} 6주 입력: 통지기한 {dl} ≠ 만료일 − 42일 {exp - timedelta(days=42)}")
    return out


# ---------- 대조군: DB 통제 1~5 ----------

def d_controls(c):
    ts, out = c["store"], []
    rd = ready(c)
    other = [x for x in c["cases"] if x["res"]["status"] == "BLOCKED"]
    if len(rd) < 1 or not other:
        return ["시험할 READY·BLOCKED 건이 없음"]
    x, b = rd[0], other[0]
    with tempfile.TemporaryDirectory() as t:
        conn = ts.connect(Path(t) / "t.db")
        mk = lambda case, cid, val=None: ts.create_review(conn, cid + ".pdf", "sha-" + cid, case["ext"], val or case["res"], None, cid)
        # 1. BLOCKED 승인 불가
        rb = mk(b, "B1")
        try:
            ts.decide(conn, rb, "APPROVED", "감사인")
            out.append("통제1: BLOCKED 를 승인할 수 있음")
        except Exception:
            pass
        # 3. 반려하면 업무 없음
        r0 = mk(x, "K1")
        o = ts.decide(conn, r0, "REJECTED", "감사인")
        if o.get("task_created") or conn.execute("SELECT COUNT(*) FROM tasks WHERE review_id=?", (r0,)).fetchone()[0]:
            out.append("통제3: 반려했는데 업무가 생김")
        # 2. 결정은 한 번
        try:
            ts.decide(conn, r0, "APPROVED", "감사인")
            out.append("통제2: 같은 검토에 두 번 결정할 수 있음")
        except Exception:
            pass
        # 승인 → 업무 1건, 기한 = 통지기한
        r1 = mk(x, "C1")
        o = ts.decide(conn, r1, "APPROVED", "감사인")
        rows = conn.execute("SELECT id, due_date, status FROM tasks WHERE contract_id='C1'").fetchall()
        if not o.get("task_created") or len(rows) != 1 or str(rows[0][1]) != str(x["res"]["notice_deadline"]):
            out.append(f"승인 후 업무 {rows} (기대: OPEN 1건, 기한 {x['res']['notice_deadline']})")
        # 조건 변경: 반려하면 유지, 승인하면 대체 (4. 진행 중 1건)
        changed = copy.deepcopy(x["res"])
        changed["notice_deadline"] = (iso(changed["notice_deadline"]) - timedelta(days=10)).isoformat()
        cmp = ts.compare_with_open_task(conn, "C1", changed)
        if not cmp or not cmp.get("changed"):
            out.append(f"조건 변경을 감지 못함: {cmp}")
        r2 = mk(x, "C1", changed)
        ts.decide(conn, r2, "REJECTED", "감사인")
        if conn.execute("SELECT status FROM tasks WHERE id=?", (rows[0][0],)).fetchone()[0] != "OPEN":
            out.append("조건 변경 반려했는데 기존 업무가 바뀜")
        r3 = mk(x, "C1", changed)
        o = ts.decide(conn, r3, "APPROVED", "감사인")
        st = dict(conn.execute("SELECT id, status FROM tasks WHERE contract_id='C1'").fetchall())
        old = conn.execute("SELECT status, superseded_by FROM tasks WHERE id=?", (rows[0][0],)).fetchone()
        if list(st.values()).count("OPEN") != 1 or old[0] != "SUPERSEDED" or old[1] != o.get("task_id"):
            out.append(f"조건 변경 승인 후 업무 상태 {st}, 기존 {old} (기대: 기존 SUPERSEDED→새 업무, OPEN 1건)")
        # SQL 로 직접 우회 (DB 가 막아야 함)
        for name, sql, args in (
                ("통제3 우회: 승인 안 된 검토에 업무 직접 생성",
                 "INSERT INTO tasks (review_id, contract_id, document_sha256, task_type, title, due_date, created_at) "
                 "VALUES (?, 'X', 'x', 'RENEWAL_NOTICE', 't', '2030-01-01', 'now')", (rb,)),
                ("통제5 우회: 대체된 업무 다시 열기", "UPDATE tasks SET status='OPEN' WHERE id=?", (rows[0][0],)),
                ("통제1 우회: BLOCKED 승인 기록 직접 입력",
                 "INSERT INTO decisions (review_id, decision, reviewer, decided_at) VALUES (?, 'APPROVED', 'x', 'now')", (rb,))):
            try:
                with conn:
                    conn.execute(sql, args)
                out.append(f"{name} 이 막히지 않음")
            except sqlite3.DatabaseError:
                pass
        # 이력: 결정마다 기록
        n_ev = conn.execute("SELECT COUNT(*) FROM events").fetchone()[0]
        if n_ev < 6:
            out.append(f"이력이 너무 적음 ({n_ev}건, 결정 5번 + 차단 1번)")
        conn.close()
    return out


ALL = [
    Invariant("V-판정", "구조", "판정은 네 가지, READY 면 오류·입력 필요 없음 + 만료일·기한 있음", v_status),
    Invariant("V-통지기한", "재수행", "통지기한 = 만료일 − 통지기간 (일·주는 달력일, 월은 같은 날짜, 없으면 말일) — 가정 1·2", v_deadline),
    Invariant("V-만료일", "재수행", "계약서 명시면 AI 값 그대로, 계산이면 기산일 + 기간 (A 응당일 전날 / B 응당일) — 가정 4", v_expiration),
    Invariant("V-근거", "재수행", "READY 의 근거 문장은 원문에 그대로, 통지일수는 근거 문장에 숫자로", v_evidence),
    Invariant("V-해당없음", "구조", "해당 없음은 AI 가 명확히 '아님'이고 원문에 자동갱신 표현이 없을 때만", v_not_applicable),
    Invariant("C-통지일수+1", "대조군", "통지일수를 1 늘리면 READY 가 아님 (값-근거 교차 확인)", c_notice_plus),
    Invariant("C-근거한글자", "대조군", "근거 문장을 한 글자 바꾸면 READY 가 아님 (원문 대조)", c_evidence_char),
    Invariant("C-만료일+1", "대조군", "계약서 명시 만료일을 하루 바꾸면 READY 가 아님", c_expiration_shift),
    Invariant("C-불분명", "대조군", "자동갱신 여부가 불분명하면 READY 도 해당 없음도 아님 (Fail-Safe)", c_unclear),
    Invariant("C-누락방지", "대조군", "AI 가 '아님'이어도 원문에 자동갱신 표현이 있으면 해당 없음이 아님 (v4)", c_false_with_words),
    Invariant("C-범위", "대조군", "통지일수 0·366·음수면 READY 가 아님 (1~365)", c_out_of_range),
    Invariant("C-담당자입력", "대조군", "기산일·6주 입력 → 만료일·기한이 다시 계산한 값과 같고, 같은 입력을 또 요구하지 않음", h_inputs),
    Invariant("C-DB통제", "대조군", "통제 1~5: 코드로도 SQL 직접 입력으로도 막힘, 조건 변경은 승인 시에만 대체, 이력 기록", d_controls),
]


def behaviour(c) -> str:
    rows = [(x["set"], x["contract"], x["res"]["status"], str(x["res"]["notice_deadline"]), str(x["res"]["expiration_date"]))
            for x in c["cases"]]
    return hashlib.sha256(json.dumps(rows, ensure_ascii=False).encode()).hexdigest()[:16]


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--repo", type=Path, default=ROOT.parent / "contract-to-action")
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--cache-dir", type=Path, default=None)
    args = ap.parse_args(argv)
    ctx = None
    try:
        ctx = build_ctx(args.repo.resolve(), args.cache_dir)
    except FileNotFoundError as e:
        print(f"계약서 프로젝트 파일이 없습니다: {e}")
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
