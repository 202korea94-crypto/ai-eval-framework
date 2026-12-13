"""검토 에이전트 벤치마크 만들기 — XBRL 프로젝트에서 실제로 찾았던 버그를 그 코드에 다시 넣는다.

    python benchmarks/xbrl/build_cases.py [--repo ../xbrl-checker]   # benchmarks/xbrl/cases/*.json 다시 만들기
    ※ cases/ 는 고정 스냅샷 — 다시 만들면 검토 결과(저장본)와 비교가 끊기므로 필요할 때만

왜: 'AI 검토자를 썼다'가 아니라 'AI 검토자가 실제 버그를 몇 개 잡는가'를 재기 위해 (검토 모듈 평가). 대상 저장소: xbrl-checker
- 버그 사례: 지금(고친) 코드에서 고친 자리를 되돌린 판. 정답 = 그 파일·줄
- 깨끗한 사례: 지금 코드 그대로 → 헛경보를 센다
- 양쪽 모두 버그 이력 주석(E 번호·'첫 버전은' 등)을 지운다 — 남겨 두면 답을 알려 주는 셈
- '실제'는 당시 코드를 거의 그대로 되살린 것, '재구성'은 당시 버그를 지금 코드 위에 같은 모양으로 다시 만든 것
"""

from __future__ import annotations

import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3] / "xbrl-checker"     # 기본: agent-factory 옆 폴더 (--repo 로 바꿈)
OUT = Path(__file__).resolve().parent / "cases"

HISTORY = [   # 이력 주석 지우기 (원래 줄 → 바꿀 줄)
    ("            # 메시지를 자르지 않는다: 계정·Context 는 메시지 끝에 있어서, 400자로 자르던 첫 버전은 긴 경보를 집계에서 빠뜨렸다 (E21)\n", ""),
    ("UNPARSED = Counter()     # 계정·Context 를 읽지 못해 집계에서 빠진 Arelle 경보 — 0 이 아니면 결과에 함께 찍는다 (E21: 400자 자르기 버그)",
     "UNPARSED = Counter()     # 계정·Context 를 읽지 못해 집계에서 빠진 Arelle 경보"),
    ('''    """정답과 같으면 맞음. 정답이 회사 확장이면 'EXTENSION(확장 필요)'도 맞음.
    (첫 버전은 확장 정답에 EXTENSION 만 인정 → 이월이 그 회사의 작년 확장구성원을 그대로 가져온 칸을 오답으로 셌다)"""''',
     '''    """정답과 같으면 맞음. 정답이 회사 확장이면 'EXTENSION(확장 필요)'도 맞음."""'''),
]


def read(rel: str) -> str:
    text = (ROOT / rel).read_text(encoding="utf-8")
    for old, new in HISTORY:
        text = text.replace(old, new)
    return text


def mutate(text: str, old: str, new: str) -> str:
    assert text.count(old) == 1, f"바꿀 자리를 정확히 하나 찾지 못함: {old[:60]!r}"
    return text.replace(old, new)


def line_of(text: str, marker: str) -> int:
    hits = [i for i, l in enumerate(text.splitlines(), 1) if marker in l]
    assert len(hits) == 1, f"정답 줄 표시를 하나로 찾지 못함: {marker!r} → {hits}"
    return hits[0]


def case(cid: str, kind: str, origin: str, source: str, description: str, files: dict[str, str],
         gold: list[tuple[str, str]]) -> dict:
    return {"id": cid, "kind": kind, "origin": origin, "source": source, "description": description,
            "files": files, "gold": [{"file": f, "line": line_of(files[f], m)} for f, m in gold]}


def build() -> list[dict]:
    av, cv = "scripts/arelle_validate.py", "scripts/compare_validation.py"
    rr, rb = "scripts/rec_report.py", "scripts/rec_baseline.py"
    A, C, R, B = read(av), read(cv), read(rr), read(rb)
    cases = []

    # 1) E21 — Arelle 메시지 400자 자르기 + 읽지 못한 경보를 조용히 건너뜀 (실제)
    a_bug = mutate(A, '"msg": str(m.get("msg", ""))} for m in calc]}', '"msg": str(m.get("msg", ""))[:400]} for m in calc]}')
    c_bug = mutate(C, 'U1 = Path("output/u1")\nUNPARSED = Counter()     # 계정·Context 를 읽지 못해 집계에서 빠진 Arelle 경보\n',
                   'U1 = Path("output/u1")\n')
    c_bug = mutate(c_bug, '''        if not hit:
            UNPARSED[str(m.get("code"))] += 1
            continue''', '''        if not hit:
            continue''')
    c_bug = mutate(c_bug, '''    print(f"Arelle 계산 경보 중 해석 못 해 집계에서 뺀 것: {sum(UNPARSED.values())}건 {dict(UNPARSED)}")\n''', "")
    cases.append(case("e21_truncation", "bug", "실제", "E21",
                      "Arelle 메시지를 400자로 잘라 저장 → 계정·Context 가 끝에 있는 긴 경보를 정규식이 못 읽고 조용히 건너뜀 (2,771건 중 978건 누락)",
                      {av: a_bug, cv: c_bug}, [(av, "[:400]"), (cv, "if not hit:")]))

    # 2) E20 — 확장 정답이면 EXTENSION 만 맞다고 채점 → 회사의 작년 확장구성원을 그대로 이월한 칸(정답과 같음)을 오답으로 (실제)
    r_bug = mutate(R, "    return pick == gold or (not is_standard(gold) and pick == EXT)",
                   "    return pick == gold if is_standard(gold) else pick == EXT")
    cases.append(case("e20_extension_scoring", "bug", "실제", "E20",
                      "정답이 회사 확장요소일 때 EXTENSION 만 정답 처리 → 이월로 정답과 똑같은 확장 태그를 낸 칸이 오답 (자동 통과 오답 131칸 중 87칸이 가짜)",
                      {rr: r_bug}, [(rr, "return pick == gold if is_standard(gold)")]))

    # 3) E18-② — 전년도 자료를 받지 못한 회사를 '첫 도입'으로 셈 (재구성)
    b_bug = mutate(B, '''    if not r["rcept_2024"]:
        return "전년도 미확보"
    return "전년 이 표 태깅 있음"''', '''    return "전년 이 표 태깅 있음"''')
    b_bug = mutate(b_bug, '"""전년 상태 (7-2a 와 같은 세 가지) — 유형자산은 manifest 에 고정된 값, 다른 표는 같은 규칙으로 계산."""',
                   '"""전년 상태 — 유형자산은 manifest 에 고정된 값, 다른 표는 같은 규칙으로 계산."""')
    cases.append(case("e18_prior_missing", "bug", "재구성", "E18",
                      "전년도 공시를 받지 못한 회사(prior 칸 0개)를 '전년 이 표 태깅 없음(첫 도입)'으로 분류 → 데이터 추가에 따라 묶음별 결과가 바뀜",
                      {rb: b_bug}, [(rb, 'return "전년 이 표 태깅 있음" if prior_cells')]))

    # 4) E18-④ — 검색 사전에 평가용 회사가 섞임 (재구성)
    b_bug = mutate(B, '''    dev = [r for r in manifest["filings"] if r["group"] == "개발"]     # 사전은 개발용 5개사 공시 전체 (표가 없어도 라벨은 씀)''',
                   '''    dev = manifest["filings"]     # 사전은 공시 전체 (표가 없어도 라벨은 씀)''')
    cases.append(case("e18_lexicon_leak", "bug", "재구성", "E18",
                      "검색 사전을 평가용 회사까지 포함해 만듦 → 평가용 정답 라벨이 사전에 섞임(데이터 누출)",
                      {rb: b_bug}, [(rb, 'dev = manifest["filings"]')]))

    # 5) E18-③ — '최종' 정확도를 유형자산 종류 구성원만으로 채점 (재구성)
    b_bug = mutate(B, '    out["최종"] = out["요소"] and out["전체 차원"]', '    out["최종"] = out["요소"] and out["종류 구성원"]')
    cases.append(case("e18_dims_scoring", "bug", "재구성", "E18",
                      "차원이 2개 이상인 칸(장부금액 구분 × 자산 종류)을 자산 종류 구성원만 보고 '최종' 정답 처리 → 과대평가",
                      {rb: b_bug}, [(rb, 'out["최종"] = out["요소"] and out["종류 구성원"]')]))

    # 깨끗한 사례 — 지금 코드 (헛경보 세기)
    cases.append(case("clean_u1", "clean", "현재", "-", "고친 뒤 코드 (Arelle 비교)", {av: A, cv: C}, []))
    cases.append(case("clean_report", "clean", "현재", "-", "고친 뒤 코드 (평가 리포트)", {rr: R}, []))
    cases.append(case("clean_baseline", "clean", "현재", "-", "고친 뒤 코드 (기준선·채점)", {rb: B}, []))
    return cases


if __name__ == "__main__":
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument("--repo", type=Path, default=ROOT, help="xbrl-checker 저장소 경로")
    ROOT = ap.parse_args().repo.resolve()
    if not (ROOT / "scripts" / "rec_report.py").exists():
        raise SystemExit(f"xbrl-checker 저장소를 찾지 못함: {ROOT} (--repo 로 경로를 주세요)")
    OUT.mkdir(parents=True, exist_ok=True)
    for c in build():
        (OUT / f"{c['id']}.json").write_text(json.dumps(c, ensure_ascii=False, indent=1), encoding="utf-8")
        print(c["id"], c["kind"], c["origin"], [f"{g['file']}:{g['line']}" for g in c["gold"]])
