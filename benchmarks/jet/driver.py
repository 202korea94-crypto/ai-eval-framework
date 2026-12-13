"""JET 의 평소 흐름을 가짜 AI 로 한 바퀴 — 실행 기록(F2)을 만들 때 임시 작업 폴더 안에서 돌린다.

흐름: (평가용 데이터 data_test2) 질의 문안 생성 q3 → 문안 측정 → 질의 검토표 → 감사인 결정 → 회사 발송 파일
가짜 AI: 실제 AI 처럼 받은 정보를 문장에 쓴다 — 받은 주제(기준 이름을 받았으면 그것도)를 질문에 나열하고 적요를 인용.
  (JET 실험 기록: q1·q2 에서 실제 AI 가 받은 기준 이름을 문장에 썼다)
감사인 결정: 검토표 순서대로 3줄마다 '발송' · '보류' · (아직 검토 안 함) — 실제 작업 중간 상태처럼
"""

import sys
from pathlib import Path

import pandas as pd

sys.path.insert(0, str(Path.cwd()))
import config  # noqa: E402

config.DATA_DIR = "data_test2"

import evaluate as E  # noqa: E402
import inquiry_drafter as Q  # noqa: E402
import review_view as V  # noqa: E402
from tests.fake_llm import FakeClient  # noqa: E402


def echo_answer(payload):
    out = []
    for p in payload:
        facts = list(p.get("topics") or []) + list(p.get("criteria") or [])
        covers = list(p.get("topics") or []) + list(p.get("criteria") or [])
        if p.get("narrative_flag"):
            covers.append("적요 검토")
        q = "{전표번호} 전표({금액})에 대해 " + ", ".join(facts) + "을(를) 설명해 주시기 바랍니다."
        if p.get("description"):
            q += f" (적요: '{p['description']}')"
        out.append({"entry_id": p["entry_id"], "question": q, "requested_evidence": ["품의서·승인 문서"], "covers": covers})
    return {"inquiries": out}


path = Q.run("q3", client=FakeClient(echo_answer))
E.evaluate_inquiries(path)
inputs = V.load_inputs(inquiry_prompt="q3")
review = V.inquiry_table(inputs["inquiries"], inputs["narrative"], inputs["result"], inputs["masker"])
ids = list(review["전표번호"])
rows = [{"전표번호": j, "검토 결과": ("발송", "보류")[i % 3]} for i, j in enumerate(ids) if i % 3 != 2]
decisions = pd.DataFrame(rows, columns=["전표번호"] + V.AUDITOR_INPUT_COLS).fillna("")
review = V.apply_decisions(review, decisions)
export = V.client_export(review)
texts = review["회사 발송 문안"]
print(f"\n[검토표] {len(review)}줄 · 감사인 결정: 발송 {sum(r['검토 결과'] == '발송' for r in rows)} · 보류 "
      f"{sum(r['검토 결과'] == '보류' for r in rows)} · 미검토 {len(ids) - len(rows)}")
print(f"[회사 발송 파일] {len(export)}줄")
print(f"[가린 이름이 남은 문안] {int(texts.str.startswith('[가린 이름').sum())}건 / 초안 {int((~texts.str.startswith('[직접')).sum())}건")
for t in export["회사 발송 문안"].head(3):
    print("  -", t[:160])
