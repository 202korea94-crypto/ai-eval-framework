"""검토 에이전트 (검토 모듈 1번 부품: 코드 읽기) — 코드를 고치지 않고 '결과를 틀리게 만드는 문제'만 보고한다.

도메인 지식은 넣지 않는다 (XBRL·회계 단어 없음) → 다른 프로젝트(JET·계약서)에도 그대로 쓰려고.
출력은 구조화 JSON (file, line, severity …) → 채점·화면이 코드로 처리.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

PROMPT_VERSION = "review.v1"          # 코드만 (F1)
EVIDENCE_VERSION = "review.v2"        # 코드 + 실행 기록 (F2)
SEVERITY = ("high", "medium", "low")
CATEGORY = ("데이터 누출", "채점 오류", "조용한 누락", "논리 오류", "예외 처리", "기타")

SYSTEM_PROMPT = """너는 데이터 분석·평가 파이프라인 코드를 검토하는 '검토자'다. 코드를 고치지 않고 문제만 보고한다.

[찾을 것] 실행 결과의 숫자나 결론을 틀리게 만드는 문제
- 데이터 누출: 평가용 데이터나 정답이 학습·사전 만들기·조정 단계에 섞임
- 채점 오류: 정답 판정·분모·묶음 분류가 주석·docstring·모듈 설명에 적힌 의도와 다름
- 조용한 누락: 데이터가 잘리거나 건너뛰어지는데 그 개수를 알리지 않음
- 논리 오류: 빠진 분기, 반대 조건, 잘못된 기본값
- 예외 처리: 빈 입력·형식 오류·외부 호출 실패를 다루지 않아 틀린 결과가 나옴

[찾지 않을 것] 스타일, 이름, 성능, 취향, 테스트 부족 자체

[출력] 정해진 JSON 만. findings 의 각 항목:
- file: 입력에 나온 파일 경로 그대로
- line: 그 파일 안의 줄 번호 (입력 왼쪽 숫자). 문제가 시작되는 줄
- severity: high = 결과 숫자가 틀린다 / medium = 조건에 따라 틀릴 수 있다 / low = 사소함
- category: 위 다섯 가지 또는 기타
- title: 한 줄 / explanation: 한국어 2문장 이내, 왜 결과가 틀리는지
확실하지 않으면 severity 를 낮춘다. 문제가 없으면 빈 목록을 낸다. 지어내지 않는다."""

EVIDENCE_SECTION = """

[실행 기록] 이 코드를 실제 데이터로 돌린 기록이 함께 온다.
- 줄 번호 옆 'N회' = 그 줄이 실행된 횟수, '·' = 실행되지 않은 줄(또는 주석·빈 줄·정의만 있는 줄)
- 끝에 실행 출력의 마지막 부분이 붙는다
기록과 코드를 함께 보고 다음을 확인한다: 데이터를 건너뛰거나 버리는 줄이 여러 번 실행됐는데 그 개수를 알리지 않는가,
한 번도 실행되지 않은 분기가 의도와 어긋나는가, 출력의 숫자끼리 앞뒤가 맞는가.
실행 횟수만으로 문제라고 단정하지 말고, 코드·주석에 적힌 의도와 비교해 판단한다."""

_FINDING = {
    "type": "object",
    "properties": {
        "file": {"type": "string"}, "line": {"type": "integer"},
        "severity": {"type": "string", "enum": list(SEVERITY)},
        "category": {"type": "string", "enum": list(CATEGORY)},
        "title": {"type": "string"}, "explanation": {"type": "string"},
    },
    "required": ["file", "line", "severity", "category", "title", "explanation"],
    "additionalProperties": False,
}
SCHEMA = {"type": "object", "properties": {"findings": {"type": "array", "items": _FINDING}},
          "required": ["findings"], "additionalProperties": False}


def numbered(files: dict[str, str], counts: dict[str, dict[str, int]] | None = None) -> str:
    out = []
    for path, text in files.items():
        out.append(f"===== {path} =====")
        c = (counts or {}).get(path, {})
        for i, line in enumerate(text.splitlines(), 1):
            if counts is None:
                out.append(f"{i:4d} | {line}")
            else:
                n = c.get(str(i))
                out.append(f"{i:4d} | {(f'{n:,}회' if n else '·'):>9} | {line}")
    return "\n".join(out)


def user_message(files: dict[str, str], context: str, evidence: dict | None = None) -> str:
    if evidence is None:
        return f"[프로젝트] {context}\n\n[검토할 코드]\n{numbered(files)}"
    tails = "\n\n".join(f"$ {r['cmd']} (종료 코드 {r['returncode']})\n{r['stdout_tail']}" for r in evidence["runs"][-2:])
    return (f"[프로젝트] {context}\n\n[검토할 코드 + 줄별 실행 횟수]\n{numbered(files, evidence['counts'])}"
            f"\n\n[실행 출력 끝부분]\n{tails}")


def review(client, model: str, files: dict[str, str], context: str, cache_dir: Path, sample: int = 0,
           evidence: dict | None = None) -> dict:
    """반환: {"findings": [...], "usage": {...}, "cached": bool, "error": str|None}. 같은 입력이면 저장본.
    evidence(실행 기록)가 있으면 v2 지침 = v1 지침 + 실행 기록 단락. 없으면 v1 그대로 (F1 저장본과 같은 키)."""
    msg = user_message(files, context, evidence)
    version, system = (PROMPT_VERSION, SYSTEM_PROMPT) if evidence is None else (EVIDENCE_VERSION, SYSTEM_PROMPT + EVIDENCE_SECTION)
    key = hashlib.sha256(json.dumps([model, version, system, msg, sample], ensure_ascii=False).encode()).hexdigest()[:20]
    path = cache_dir / f"{key}.json"
    if path.exists():
        return {**json.loads(path.read_text(encoding="utf-8")), "cached": True}
    try:
        resp = client.chat.completions.create(
            model=model,
            messages=[{"role": "system", "content": system}, {"role": "user", "content": msg}],
            response_format={"type": "json_schema", "json_schema": {"name": "review", "strict": True, "schema": SCHEMA}},
        )
        findings = json.loads(resp.choices[0].message.content or "{}").get("findings", [])
        usage = {"input": resp.usage.prompt_tokens, "output": resp.usage.completion_tokens} if resp.usage else {}
    except json.JSONDecodeError:
        return {"findings": [], "usage": {}, "cached": False, "error": "응답이 JSON 이 아님"}
    except Exception as e:             # 키가 섞이지 않게 종류만
        return {"findings": [], "usage": {}, "cached": False, "error": f"API 실패: {type(e).__name__}"}
    rec = {"model": model, "prompt_version": version, "sample": sample, "findings": findings, "usage": usage, "error": None}
    cache_dir.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(rec, ensure_ascii=False, indent=1), encoding="utf-8")
    return {**rec, "cached": False}
