"""검토 에이전트 (검토 모듈 1번 부품: 코드 읽기) — 코드를 고치지 않고 '결과를 틀리게 만드는 문제'만 보고한다.

도메인 지식은 넣지 않는다 (XBRL·회계 단어 없음) → 다른 프로젝트(JET·계약서)에도 그대로 쓰려고.
출력은 구조화 JSON (file, line, severity …) → 채점·화면이 코드로 처리.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

PROMPT_VERSION = "review.v1"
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


def numbered(files: dict[str, str]) -> str:
    out = []
    for path, text in files.items():
        out.append(f"===== {path} =====")
        out += [f"{i:4d} | {line}" for i, line in enumerate(text.splitlines(), 1)]
    return "\n".join(out)


def user_message(files: dict[str, str], context: str) -> str:
    return f"[프로젝트] {context}\n\n[검토할 코드]\n{numbered(files)}"


def review(client, model: str, files: dict[str, str], context: str, cache_dir: Path, sample: int = 0) -> dict:
    """반환: {"findings": [...], "usage": {...}, "cached": bool, "error": str|None}. 같은 입력이면 저장본."""
    msg = user_message(files, context)
    key = hashlib.sha256(json.dumps([model, PROMPT_VERSION, SYSTEM_PROMPT, msg, sample], ensure_ascii=False).encode()).hexdigest()[:20]
    path = cache_dir / f"{key}.json"
    if path.exists():
        return {**json.loads(path.read_text(encoding="utf-8")), "cached": True}
    try:
        resp = client.chat.completions.create(
            model=model,
            messages=[{"role": "system", "content": SYSTEM_PROMPT}, {"role": "user", "content": msg}],
            response_format={"type": "json_schema", "json_schema": {"name": "review", "strict": True, "schema": SCHEMA}},
        )
        findings = json.loads(resp.choices[0].message.content or "{}").get("findings", [])
        usage = {"input": resp.usage.prompt_tokens, "output": resp.usage.completion_tokens} if resp.usage else {}
    except json.JSONDecodeError:
        return {"findings": [], "usage": {}, "cached": False, "error": "응답이 JSON 이 아님"}
    except Exception as e:             # 키가 섞이지 않게 종류만
        return {"findings": [], "usage": {}, "cached": False, "error": f"API 실패: {type(e).__name__}"}
    rec = {"model": model, "prompt_version": PROMPT_VERSION, "sample": sample, "findings": findings, "usage": usage, "error": None}
    cache_dir.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(rec, ensure_ascii=False, indent=1), encoding="utf-8")
    return {**rec, "cached": False}
