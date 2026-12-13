"""JET 벤치마크 만들기 — jet-assistant 의 지금 코드에 과거 버그(실제 4)와 흔한 데이터 처리 버그(인공 3)를 넣는다.

    python benchmarks/jet/build_cases.py [--repo ../jet-assistant]

왜 JET 인가: 검토 모듈(F1 코드 읽기·F2 실행 기록)은 XBRL 사례를 보면서 만들었다 → 처음 보는 프로젝트에서도 통하는지(F3) 확인.
- 실제 4개: jet-assistant docs/EXPERIMENT_LOG.md 에 기록된, 사람이 찾아 고친 문제를 그 자리에 되돌림
- 인공 3개: 검토자를 JET 에 돌리기 전에 정한 흔한 버그 종류(경계 날짜, 분자에 다른 묶음 섞임, 요일 하나 차이)
- 버그 이력 주석('공백으로 지우면 …' 등)은 양쪽 모두 지운다. 기능 설명(docstring)은 그대로 둔다
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2] / "jet-assistant"

HISTORY = [
    ('            rest = rest.replace(name, "\\x00")   # 공백으로 지우면 "(주) 구매"가 회사명 패턴에 다시 걸림',
     '            rest = rest.replace(name, "\\x00")'),
]


def read(rel: str) -> str:
    text = (ROOT / rel).read_text(encoding="utf-8")
    for old, new in HISTORY:
        text = text.replace(old, new)
    return text


def mutate(text: str, old: str, new: str) -> str:
    assert text.count(old) == 1, f"바꿀 자리를 정확히 하나 찾지 못함: {old[:70]!r}"
    return text.replace(old, new)


def line_of(text: str, marker: str) -> int:
    hits = [i for i, l in enumerate(text.splitlines(), 1) if marker in l]
    assert len(hits) == 1, f"정답 줄 표시를 하나로 찾지 못함: {marker!r} → {hits}"
    return hits[0]


def case(cid, kind, origin, source, description, files, gold):
    return {"id": cid, "kind": kind, "origin": origin, "source": source, "description": description,
            "files": files, "gold": [{"file": f, "line": line_of(files[f], m)} for f, m in gold]}


def build() -> list[dict]:
    rv, mk, iq = "review_view.py", "masking.py", "inquiry_drafter.py"
    ig, ev, jr = "integrity.py", "evaluate.py", "jet_rules.py"
    RV, MK, IQ, IG, EV, JR = (read(x) for x in (rv, mk, iq, ig, ev, jr))
    cases = []

    # J1 (실제, 실험 기록 6장) — 회사 발송 파일에서 '보류'만 빼서 미검토 문안도 나감
    bug = mutate(RV, '''    if row.get("검토 결과", "") not in SEND_OK:
        return "감사인 검토 전" if not row.get("검토 결과") else "보류"''', '''    if row.get("검토 결과", "") == "보류":
        return "보류"''')
    cases.append(case("j1_export_unreviewed", "bug", "실제", "JET 6장", "회사 발송 파일이 '보류'만 빼고 감사인이 검토하지 않은 문안도 내보냄",
                      {rv: bug}, [(rv, 'if row.get("검토 결과", "") == "보류":')]))

    # J2 (실제, 6장) — 이름 복원 때 지운 자리를 공백으로 채워 "(주) 구매"가 회사명으로 다시 잡힘
    bug = mutate(MK, '            rest = rest.replace(name, "\\x00")', '            rest = rest.replace(name, " ")')
    cases.append(case("j2_unmask_space", "bug", "실제", "JET 6장", "찾은 이름을 공백으로 지워 남은 글자('(주) 구매')가 회사명 패턴에 다시 걸림 → 이름 개수가 틀려 복원 실패",
                      {mk: bug}, [(mk, 'rest = rest.replace(name, " ")')]))

    # J3 (실제, 5-4) — 다른 주제에 포함된 주제를 지우지 않음 → 질문에 같은 말이 두 번
    bug = mutate(IQ, '''    topics = list(dict.fromkeys(topics))
    # 다른 주제 안에 이미 들어 있는 주제는 뺀다
    # 예: "거래 내용"은 "이 계정으로 처리한 사유와 거래 내용"에 포함 → 질문에 같은 말이 두 번 나오는 것 방지
    topics = [t for t in topics if not any(t != o and t in o for o in topics)]
''', '''    topics = list(dict.fromkeys(topics))
''')
    cases.append(case("j3_topics_contained", "bug", "실제", "JET 5-4", "다른 주제에 포함된 주제를 남겨 질문에 같은 내용이 두 번 (예: '…처리한 사유와 거래 내용, 그리고 거래 내용')",
                      {iq: bug}, [(iq, "topics = list(dict.fromkeys(topics))")]))

    # J4 (실제, 5-1~5-3) — q3 인데 선별 기준 이름까지 AI 에 보냄 → 회사 문안에 감사 절차 노출 위험
    bug = mutate(IQ, '''        if prompt_name in TOPIC_PROMPTS:
            item["topics"] = t["topics"]
''', '''        if prompt_name in TOPIC_PROMPTS:
            item["topics"] = t["topics"]
            item["criteria"] = t["criteria"]
''')
    cases.append(case("j4_criteria_leak", "bug", "실제", "JET 5장", "q3(사실 주제만 보내기)인데 선별 기준 이름도 AI 에 보냄 → 회사에 보낼 질문에 감사 절차가 드러날 수 있음",
                      {iq: bug}, [(iq, "item[\"topics\"] = t[\"topics\"]")]))

    # S1 (인공) — 당기 범위에서 결산일(12/31)이 빠짐
    bug = mutate(IG, 'fy = lines[lines["posting_date"].between(config.FISCAL_YEAR_START, config.FISCAL_YEAR_END)]',
                 'fy = lines[lines["posting_date"].between(config.FISCAL_YEAR_START, config.FISCAL_YEAR_END, inclusive="left")]')
    cases.append(case("s1_year_end_excluded", "bug", "인공", "-", "당기 분개를 고를 때 결산일(12/31) 전표가 빠짐 → 시산표 대사가 틀림",
                      {ig: bug}, [(ig, 'inclusive="left"')]))

    # S2 (인공) — '기준으로 잡아야 할 이상'의 찾음 수에 적요형 이상까지 섞여 셈
    bug = mutate(EV, '''        "rule_based_found": int((merged["rule_based"] & merged["selected"]).sum()),''',
                 '''        "rule_based_found": int(merged["selected"].sum()),''')
    cases.append(case("s2_found_mixed_groups", "bug", "인공", "-", "기준형 이상의 '찾음' 수에 적요형 이상(선별된 것)까지 더해 탐지율이 부풀려짐",
                      {ev: bug}, [(ev, '"rule_based_found": int(merged["selected"].sum()),')]))

    # S3 (인공) — 주말 판정이 일요일만 (토요일 누락)
    bug = mutate(JR, "off = _flag(day, lambda d: d.weekday() >= 5 or d in config.HOLIDAYS)",
                 "off = _flag(day, lambda d: d.weekday() > 5 or d in config.HOLIDAYS)")
    cases.append(case("s3_saturday_missed", "bug", "인공", "-", "주말 입력 기준이 일요일만 잡고 토요일을 놓침",
                      {jr: bug}, [(jr, "d.weekday() > 5")]))

    for f, text, cid in ((rv, RV, "clean_review_view"), (mk, MK, "clean_masking"), (iq, IQ, "clean_inquiry"),
                         (ig, IG, "clean_integrity"), (ev, EV, "clean_evaluate"), (jr, JR, "clean_rules")):
        cases.append(case(cid, "clean", "현재", "-", f"고친 뒤 코드 ({f})", {f: text}, []))
    return cases


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--repo", type=Path, default=ROOT)
    ROOT = ap.parse_args().repo.resolve()
    out = HERE / "cases"
    out.mkdir(exist_ok=True)
    for c in build():
        (out / f"{c['id']}.json").write_text(json.dumps(c, ensure_ascii=False, indent=1), encoding="utf-8")
        print(c["id"], c["kind"], c["origin"], [f"{g['file']}:{g['line']}" for g in c["gold"]])
