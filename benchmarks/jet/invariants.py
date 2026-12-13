"""JET 도메인 규칙 — config.py 의 기준 설명과 README 만 보고 쓴 검사 (기준 구현 코드는 보지 않음).

보정 (돌연변이를 만들기 전, 깨끗한 코드에서 어긋난 4건 — 모두 내 읽기 오류):
  R02·R03·R05 는 수기 전표만 (자동 전표는 사람 입력이 아님), R12 는 손익 계정(4·5·8·9로 시작)만.
  config·README 에는 없고 기준 함수의 설명 문장(docstring)에만 적힌 조건 → 그 문장을 근거로 고침

    python benchmarks/jet/invariants.py [--repo ../jet-assistant] [--data data_test2]

재수행: 기준 설명대로 원자료(분개장·사용자·거래처)에서 다시 계산 → 프로그램이 붙인 기준과 같아야 한다
구조  : 점수 = 가중치 합, 선별 = 단독 기준 또는 점수 ≥ 3, 참고 = 선별 안 됨 & 점수 > 0, 모집단 빠짐·중복 없음
대조군: 일부러 망가뜨린 분개장·시산표를 넣으면 완전성 대사가 FAIL 이어야 한다 / 이름을 넣은 문장은 가려져야 한다
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import timedelta
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(ROOT))

from aieval.review.invariants import Invariant, run, summary  # noqa: E402


def build_ctx(repo: Path, data: str, cache_dir: Path | None = None) -> dict:
    """cache_dir: 분개장 읽기·전표 묶기(5초) 결과를 저장해 다시 쓴다. 열쇠 = ledger_data.py 와 분개장 파일의 지문 →
    전표 묶기 코드가 바뀐(돌연변이) 경우엔 열쇠가 달라 새로 계산한다 (틀린 재사용이 생길 수 없음)."""
    sys.path.insert(0, str(repo))
    import config
    config.DATA_DIR = data
    from integrity import reconcile
    from jet_rules import apply_rules
    from ledger_data import load_counterparties, load_lines, load_trial_balance, load_users, to_entries
    from masking import Masker
    lines = entries = None
    if cache_dir is not None:
        import hashlib
        import os
        import pickle
        h = hashlib.sha256((repo / "ledger_data.py").read_bytes() + (repo / data / "ledger.csv").read_bytes()).hexdigest()[:16]
        cache = Path(cache_dir) / f"jet_entries_{data}_{h}.pkl"
        if cache.exists():
            lines, entries = pickle.loads(cache.read_bytes())
    if entries is None:
        lines = load_lines()
        entries = to_entries(lines)
        if cache_dir is not None:
            Path(cache_dir).mkdir(parents=True, exist_ok=True)
            tmp = cache.with_suffix(f".{os.getpid()}.tmp")           # 동시에 쓰는 작업끼리 부딪히지 않게
            tmp.write_bytes(pickle.dumps((lines, entries)))
            os.replace(tmp, cache)
    tb = load_trial_balance()
    users, cps = load_users(), load_counterparties()
    result, info = apply_rules(entries, lines, users, cps)
    return {"config": config, "lines": lines, "tb": tb, "users": users, "cps": cps, "entries": entries,
            "result": result, "info": info, "reconcile": reconcile, "masker": Masker.from_reference(cps, users)}


# ---------- 재수행: 기준 설명 → 기대 전표 집합 ----------

def fy_entries(c):
    cfg = c["config"]
    return c["entries"][c["entries"]["posting_date"].between(cfg.FISCAL_YEAR_START, cfg.FISCAL_YEAR_END)]


def flagged(c, code) -> set:
    r = c["result"]
    return set(r.loc[r["rules"].map(lambda rs: code in rs), "je_id"])


def same(c, code, expected: set, scope: set | None = None) -> list[str]:
    got = flagged(c, code)
    if scope is not None:
        got &= scope
    miss, extra = sorted(expected - got), sorted(got - expected)
    return [f"{code} 빠짐 {j}" for j in miss[:5]] + [f"{code} 잘못 붙음 {j}" for j in extra[:5]] + \
           ([f"{code} 빠짐 {len(miss)}건 · 잘못 붙음 {len(extra)}건"] if len(miss) + len(extra) > 10 else [])


def rule(code, text, expected_fn, scope_fn=None):
    def check(c):
        fy = fy_entries(c)
        return same(c, code, set(fy.loc[expected_fn(c, fy), "je_id"]), set(scope_fn(c, fy)) if scope_fn else set(fy["je_id"]))
    return Invariant(f"V-{code}", "재수행", text, check)


def manual(fy):
    return fy["source"] == "수기"


def users_by(c, col):
    return dict(zip(c["users"]["user_id"], c["users"][col]))


def r16_expected(c, fy):
    leave, role = users_by(c, "leave_date"), users_by(c, "role")
    def bad(row):
        for uid in (row.preparer_id, row.approver_id):
            ld = leave.get(uid)
            if ld is not None and ld == ld and row.entry_date > ld:      # ld == ld: NaT 제외
                return True
        return bool(row.approver_id) and row.approver_id in role and c["config"].APPROVER_ROLE_KEYWORD not in role[row.approver_id]
    return fy.apply(bad, axis=1)


REPERFORM = [
    rule("R01", "결산일(FISCAL_YEAR_END) 이후에 입력한 당기 전표", lambda c, fy: fy["entry_date"] > c["config"].FISCAL_YEAR_END),
    rule("R02", "주말·공휴일(HOLIDAYS)에 입력한 수기 전표",
         lambda c, fy: fy["entry_date"].map(lambda d: d.weekday() >= 5 or d in c["config"].HOLIDAYS) & manual(fy)),
    rule("R03", "심야 입력(수기): LATE_NIGHT_START 시 ~ 다음날 LATE_NIGHT_END 시",
         lambda c, fy: fy["entry_datetime"].dt.hour.map(lambda h: h >= c["config"].LATE_NIGHT_START or h < c["config"].LATE_NIGHT_END)
         & manual(fy)),
    rule("R04", "ROUND_AMOUNT_UNIT 단위로 딱 떨어지는 ROUND_AMOUNT_MIN 이상 금액",
         lambda c, fy: (fy["amount"] >= c["config"].ROUND_AMOUNT_MIN) & (fy["amount"] % c["config"].ROUND_AMOUNT_UNIT == 0)),
    rule("R05", "입력자 = 승인자 또는 미승인 (수기)",
         lambda c, fy: ((fy["preparer_id"] == fy["approver_id"]) | (fy["approver_id"] == "")) & manual(fy)),
    rule("R08", "수행중요성(PERFORMANCE_MATERIALITY) 초과", lambda c, fy: fy["amount"] > c["config"].PERFORMANCE_MATERIALITY),
    rule("R11", "전기일보다 BACKDATE_DAYS 일 이상 늦게 입력",
         lambda c, fy: (fy["entry_date"] - fy["posting_date"]).map(lambda d: d.days) >= c["config"].BACKDATE_DAYS),
    rule("R12", "기말 마지막 PERIOD_END_DAYS 일의 PERIOD_END_MIN_AMOUNT 이상 손익 전표",
         lambda c, fy: (fy["posting_date"] > c["config"].FISCAL_YEAR_END - timedelta(days=c["config"].PERIOD_END_DAYS))
         & (fy["amount"] >= c["config"].PERIOD_END_MIN_AMOUNT)
         & fy["accounts"].map(lambda a: any(str(x)[0] in "4589" for x in a))),
    rule("R16", "퇴사일 이후 입력·승인했거나, 권한에 '승인'이 없는 사용자가 승인", r16_expected),
    rule("R17", "경영진(EXECUTIVE_POSITIONS)이 직접 입력",
         lambda c, fy: fy["preparer_id"].map(users_by(c, "position")).isin(c["config"].EXECUTIVE_POSITIONS)),
    rule("R18", "수기 전표", lambda c, fy: fy["source"] == "수기"),
    rule("R19", "가계정·잡계정(SUSPENSE_ACCOUNTS) 사용", lambda c, fy: fy["accounts"].map(lambda a: bool(a & c["config"].SUSPENSE_ACCOUNTS))),
    rule("R20", "추정 계정(ESTIMATE_ACCOUNTS) 조정", lambda c, fy: fy["accounts"].map(lambda a: bool(a & c["config"].ESTIMATE_ACCOUNTS))),
    rule("R21", "특수관계자(related_party=Y) 거래",
         lambda c, fy: fy["counterparty_id"].isin(set(c["cps"].loc[c["cps"]["related_party"] == "Y", "counterparty_id"]))),
]


# ---------- 구조 ----------

def s_score(c):
    cfg, r = c["config"], c["result"]
    bad = r[r["score"] != r["rules"].map(lambda rs: sum(cfg.RULE_WEIGHTS.get(x, 0) for x in rs))]
    return [f"점수 ≠ 가중치 합 {j}" for j in bad["je_id"][:5]]


def s_select(c):
    cfg, r = c["config"], c["result"]
    want = (r["score"] >= cfg.SELECTION_MIN_SCORE) | r["rules"].map(lambda rs: bool(set(rs) & cfg.STANDALONE_RULES))
    ref = ~want & (r["score"] > 0)
    return [f"선별 불일치 {j}" for j in r.loc[r["selected"] != want, "je_id"][:5]] + \
           [f"참고 목록 불일치 {j}" for j in r.loc[r["reference"] != ref, "je_id"][:5]]


def s_population(c):
    fy, r = set(fy_entries(c)["je_id"]), c["result"]
    out = [f"당기 전표 빠짐 {j}" for j in sorted(fy - set(r["je_id"]))[:5]]
    dup = r["je_id"][r["je_id"].duplicated()]
    out += [f"중복 {j}" for j in dup[:5]]
    extra = r[~r["je_id"].isin(fy)]
    out += [f"당기 아닌데 R10 없이 포함 {j}" for j in extra.loc[~extra["rules"].map(lambda rs: "R10" in rs), "je_id"][:5]]
    return out


def s_counts(c):
    r, counts = c["result"], c["info"]["rule_counts"]
    return [f"{k} 집계 {v} ≠ 결과 {int(r['rules'].map(lambda rs: k in rs).sum())}" for k, v in counts.items()
            if v != int(r["rules"].map(lambda rs: k in rs).sum())]


STRUCTURE = [
    Invariant("S-점수", "구조", "점수 = 걸린 기준 가중치(RULE_WEIGHTS) 합", s_score),
    Invariant("S-선별", "구조", "선별 = 단독 기준(STANDALONE_RULES) 또는 점수 ≥ SELECTION_MIN_SCORE, 참고 = 선별 안 됨 & 점수 > 0", s_select),
    Invariant("S-모집단", "구조", "당기 전표는 빠짐없이 한 번씩, 당기 밖은 R10 연관만", s_population),
    Invariant("S-집계", "구조", "기준별 건수 = 결과에서 그 기준이 붙은 전표 수", s_counts),
]


# ---------- 대조군 ----------

def c_clean(c):
    rep = c["reconcile"](c["lines"], c["tb"])
    by = c["lines"].groupby("je_id")[["debit", "credit"]].sum()
    mine = (by["debit"] == by["credit"]).all()
    return [] if (rep["status"] == "PASS") == bool(mine) else [f"대사 {rep['status']} 인데 직접 계산한 전표 차대 일치 = {mine}"]


def c_tampered(c):
    out, lines, tb = [], c["lines"], c["tb"]
    fy = lines[lines["posting_date"].between(c["config"].FISCAL_YEAR_START, c["config"].FISCAL_YEAR_END)]
    i = fy.index[0]
    cases = {}
    a = lines.copy(); a.loc[i, "debit" if a.loc[i, "debit"] > 0 else "credit"] += 1; cases["한 줄 금액 +1원 (C1)"] = (a, tb)
    j = fy["je_id"].iloc[len(fy) // 2]
    cases["당기 전표 하나 삭제 (C4)"] = (lines[lines["je_id"] != j], tb)
    t = tb.copy(); t.loc[t.index[0], "closing"] += 1; cases["시산표 기말 +1원 (C5)"] = (lines, t)
    b = lines.copy(); b.loc[i, "account_code"] = "999"; cases["시산표에 없는 계정 (C3)"] = (b, tb)
    for name, (ln, tbb) in cases.items():
        if c["reconcile"](ln, tbb)["status"] != "FAIL":
            out.append(f"망가뜨렸는데 PASS: {name}")
    return out


def c_masking(c):
    m, out = c["masker"], []
    names = [n for n in c["cps"]["name"] if n] + [n for n in c["users"]["name"] if n and n != "SYSTEM"]
    for n in names:
        text, k = m.mask(f"{n} 관련 대금 정산")
        if n in text or k < 1:
            out.append(f"안 가려짐: {n} → {text}")
    for d in c["lines"]["description"].drop_duplicates():
        text, _ = m.mask(d)
        left = [n for n in names if n in text]
        if left:
            out.append(f"적요에 이름 남음: {left[0]} ← {d}")
    return out


CONTROL = [
    Invariant("C-대사", "대조군", "실제 분개장: 대사 결과가 직접 계산한 전표 차대 일치와 같다", c_clean),
    Invariant("C-망가뜨림", "대조군", "금액 1원·전표 삭제·시산표·없는 계정 — 넷 다 대사 FAIL", c_tampered),
    Invariant("C-가리기", "대조군", "거래처·사용자 이름이 든 문장은 가려지고, 실제 적요에 이름이 남지 않는다", c_masking),
]

ALL = REPERFORM + STRUCTURE + CONTROL


def behaviour(c) -> str:
    """이 데이터에서 프로그램이 낸 결과의 지문 — 깨끗한 코드와 같으면 돌연변이가 이 데이터에선 아무것도 안 바꾼 것."""
    import hashlib
    r = c["result"].sort_values("je_id")
    parts = [r[["je_id", "score", "selected", "reference"]].to_csv(index=False), r["rules"].map(",".join).str.cat(sep="|")]
    parts.append(c["reconcile"](c["lines"], c["tb"])["status"])
    parts.append("|".join(c["masker"].mask(d)[0] for d in c["lines"]["description"].drop_duplicates()))
    return hashlib.sha256("".join(parts).encode()).hexdigest()[:16]


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--repo", type=Path, default=ROOT.parent / "jet-assistant")
    ap.add_argument("--data", default="data_test2")
    ap.add_argument("--json", action="store_true", help="결과를 JSON 한 줄로 (돌연변이 실행기용)")
    ap.add_argument("--cache-dir", type=Path, default=None, help="전표 묶기 결과 저장 폴더 (돌연변이 실행기용)")
    args = ap.parse_args(argv)
    try:
        ctx = build_ctx(args.repo.resolve(), args.data, args.cache_dir)
    except ModuleNotFoundError as e:
        print(f"JET 코드를 실행하려면 {e.name} 이(가) 필요합니다 — 가상환경을 켠 뒤 "
              "python -m pip install -r requirements.txt")
        return 2
    except Exception as e:
        res = [{"code": "실행", "kind": "구조", "ok": False, "n": -1, "examples": [f"{type(e).__name__}: {e}"[:300]]}]
    else:
        res = run(ALL, ctx)
    if args.json:
        print(json.dumps({"results": res, "fingerprint": behaviour(ctx) if "ctx" in dir() else ""}, ensure_ascii=False))
    else:
        print(summary(res))
    return 0 if all(r["ok"] for r in res) else 1


if __name__ == "__main__":
    sys.exit(main())
