"""검토 모듈 ③ 도메인 규칙 검사 — 결과물이 분야의 규칙을 지키는지 코드로 확인한다 (AI 없음).

왜: F1~F3 에서 AI 검토자는 '설명과 어긋나는 버그'는 잡지만 '데이터·의미 버그'는 못 잡았다.
    실행 기록(F2)도 날것이라 새 프로젝트에서는 도움이 안 됐다. 대신 분야 사람이 아는 관계를 코드로 검사한다.

두 종류 (감사 용어 그대로)
- 재수행(re-performance): 설정·설명서에 적힌 기준대로 원자료에서 다시 계산해 프로그램 결과와 대조
- 대조군(control): 일부러 망가뜨린 입력을 넣어 프로그램이 '실패'를 보고하는지 확인 (통제가 작동하나)

도메인 지식은 benchmarks/<도메인>/invariants.py 에만 둔다. 여기는 실행·요약 틀뿐.
"""

from __future__ import annotations

import traceback
from dataclasses import dataclass
from typing import Callable


@dataclass(frozen=True)
class Invariant:
    code: str
    kind: str                              # 재수행 | 구조 | 대조군
    text: str                              # 사람이 읽는 규칙 문장 (출처 포함)
    check: Callable[[dict], list[str]]     # ctx → 위반 사례 목록 (비면 통과)


def run(invariants: list[Invariant], ctx: dict, max_examples: int = 3) -> list[dict]:
    out = []
    for inv in invariants:
        try:
            bad = inv.check(ctx)
            out.append({"code": inv.code, "kind": inv.kind, "ok": not bad, "n": len(bad), "examples": bad[:max_examples]})
        except Exception as e:                                    # 검사 자체가 깨진 것도 '위반'으로 본다 (결과 모양이 바뀜)
            out.append({"code": inv.code, "kind": inv.kind, "ok": False, "n": -1,
                        "examples": [f"검사 중 오류: {type(e).__name__}: {e}"[:300]],
                        "trace": traceback.format_exc(limit=2)[-500:]})
    return out


def summary(results: list[dict]) -> str:
    bad = [r for r in results if not r["ok"]]
    lines = [f"도메인 규칙 {len(results)}개 중 위반 {len(bad)}개"]
    for r in bad:
        lines.append(f"  ✗ {r['code']} ({r['kind']}) {r['n'] if r['n'] >= 0 else '오류'}건 — {'; '.join(map(str, r['examples']))}")
    return "\n".join(lines)
