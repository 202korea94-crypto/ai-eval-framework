"""돌연변이 만들기 — 코드를 기계적으로 한 군데씩 비틀어 '처음 보는 버그'를 만든다.

왜: 검사 도구를 이미 아는 버그로 재면 그 버그에 맞춰 만든 셈이 된다 (F2 → F3 에서 개선이 재현 안 된 이유).
    돌연변이는 사람이 고르지 않으므로, 검사 규칙을 먼저 고정한 뒤 만들면 오염이 없다.

연산자 (한 돌연변이 = 한 곳만 바꿈)
  비교   <  ↔ <=,  >  ↔ >=,  == ↔ !=,  in ↔ not in
  논리   and ↔ or,  not x → x
  배열   |  ↔ &   (pandas 조건 결합)
  산술   +  ↔ -
  상수   정수 n → n+1, n−1 (0·1 포함, 큰 금액도 포함)
한계: 원래와 똑같이 동작하는 돌연변이(동등 돌연변이)가 섞인다 → 아무도 못 잡은 것 중 일부는 원래 못 잡는 게 맞다. 표본을 사람이 확인한다.
"""

from __future__ import annotations

import ast
import random
from dataclasses import dataclass

CMP_SWAP = {ast.Lt: ast.LtE, ast.LtE: ast.Lt, ast.Gt: ast.GtE, ast.GtE: ast.Gt,
            ast.Eq: ast.NotEq, ast.NotEq: ast.Eq, ast.In: ast.NotIn, ast.NotIn: ast.In}
SYM = {ast.Lt: "<", ast.LtE: "<=", ast.Gt: ">", ast.GtE: ">=", ast.Eq: "==", ast.NotEq: "!=", ast.In: "in", ast.NotIn: "not in",
       ast.BitOr: "|", ast.BitAnd: "&", ast.Add: "+", ast.Sub: "-", ast.And: "and", ast.Or: "or"}


@dataclass(frozen=True)
class Mutant:
    id: str
    file: str
    line: int
    op: str
    source: str            # 바뀐 파일 전체


def _sites(tree):
    """(노드, 연산 설명, 바꾸는 함수) 목록. docstring·주석은 AST 에 없으므로 자연히 빠진다."""
    for node in ast.walk(tree):
        if isinstance(node, ast.Compare):
            for i, op in enumerate(node.ops):
                if type(op) in CMP_SWAP:
                    new = CMP_SWAP[type(op)]
                    yield node, f"{SYM[type(op)]} → {SYM[new]}", (lambda n, i=i, new=new: n.ops.__setitem__(i, new()))
        elif isinstance(node, ast.BoolOp):
            new = ast.Or if isinstance(node.op, ast.And) else ast.And
            yield node, f"{SYM[type(node.op)]} → {SYM[new]}", (lambda n, new=new: setattr(n, "op", new()))
        elif isinstance(node, ast.BinOp) and type(node.op) in (ast.BitOr, ast.BitAnd, ast.Add, ast.Sub):
            new = {ast.BitOr: ast.BitAnd, ast.BitAnd: ast.BitOr, ast.Add: ast.Sub, ast.Sub: ast.Add}[type(node.op)]
            yield node, f"{SYM[type(node.op)]} → {SYM[new]}", (lambda n, new=new: setattr(n, "op", new()))
        elif isinstance(node, ast.Constant) and type(node.value) is int:
            for d in (1, -1):
                yield node, f"{node.value} → {node.value + d}", (lambda n, d=d: setattr(n, "value", n.value + d))
    # not x → x 는 부모를 바꿔야 해서 따로
    for parent in ast.walk(tree):
        for field, value in ast.iter_fields(parent):
            items = value if isinstance(value, list) else [value]
            for idx, child in enumerate(items):
                if isinstance(child, ast.UnaryOp) and isinstance(child.op, ast.Not):
                    def drop(_n, parent=parent, field=field, idx=idx, child=child, is_list=isinstance(value, list)):
                        if is_list:
                            getattr(parent, field)[idx] = child.operand
                        else:
                            setattr(parent, field, child.operand)
                    yield child, "not 제거", drop


def mutants(path, rel: str, skip_lines: set[int] = frozenset()) -> list[Mutant]:
    src = open(path, encoding="utf-8").read()
    n_sites = sum(1 for _ in _sites(ast.parse(src)))
    out = []
    for k in range(n_sites):
        tree = ast.parse(src)                        # 매번 새로 파싱해서 k 번째 자리만 바꾼다
        node, desc, apply = list(_sites(tree))[k]
        line = getattr(node, "lineno", 0)
        if line in skip_lines:
            continue
        apply(node)
        try:
            new = ast.unparse(ast.fix_missing_locations(tree))
            compile(new, rel, "exec")
        except (SyntaxError, ValueError):
            continue
        out.append(Mutant(f"{rel}:{line}:{k}", rel, line, desc, new))
    return out


def sample(ms: list[Mutant], n: int, seed: int = 0) -> list[Mutant]:
    if len(ms) <= n:
        return ms
    return sorted(random.Random(seed).sample(ms, n), key=lambda m: (m.file, m.line, m.id))


# ---------- 실행 ----------
import hashlib  # noqa: E402
import json  # noqa: E402
import os  # noqa: E402
import shutil  # noqa: E402
import subprocess  # noqa: E402
from pathlib import Path  # noqa: E402


def utf8_env() -> dict:
    """하위 프로그램 실행 환경.
    - PYTHONDONTWRITEBYTECODE: 같은 초에 덮어쓴 파일의 옛 바이트코드를 쓰는 문제 방지 (F6)
    - PYTHONIOENCODING·PYTHONUTF8: Windows 에서 출력이 파이프로 넘어갈 때 cp949 로 바뀌어 한글 JSON 이 깨지는 문제 방지 (F10, 집 PC 에서 겪음)"""
    return {**os.environ, "PYTHONDONTWRITEBYTECODE": "1", "PYTHONIOENCODING": "utf-8", "PYTHONUTF8": "1"}


def run_one(work: Path, m: Mutant, checks: dict[str, list[str]], timeout: int = 180,
            pristine: dict[str, bytes] | None = None) -> dict:
    """작업 폴더의 파일 하나를 돌연변이로 바꾸고 검사들을 돌린 뒤 되돌린다.
    checks: 이름 → 명령. 종료 코드 0 = 통과(못 잡음), 그 외 = 잡음. 시간 초과도 잡음으로 본다.
    pristine: 대상 파일들의 원본 내용. 주면 돌리기 전에 모두 원본으로 덮어쓴다 —
              실행을 강제로 멈추면 되돌리기(finally)가 안 돌아 이전 돌연변이가 남는다 (F6 에서 실제로 겪음)."""
    target = work / m.file
    for rel, data in (pristine or {}).items():
        if (work / rel).read_bytes() != data:
            (work / rel).write_bytes(data)
    original = pristine[m.file] if pristine and m.file in pristine else target.read_bytes()
    env = utf8_env()
    out = {"id": m.id, "file": m.file, "line": m.line, "op": m.op}
    try:
        shutil.rmtree(work / "__pycache__", ignore_errors=True)
        target.write_text(m.source, encoding="utf-8")
        for name, cmd in checks.items():
            # 명령 하나, 또는 단계 목록(빠른 것 먼저). 앞 단계가 잡으면 뒤 단계는 건너뜀 — 결과는 전부 돌린 것과 같다
            stages = cmd if cmd and isinstance(cmd[0], list) else [cmd]
            out[name], out[f"{name}_out"], out[f"{name}_stage"] = False, "", 0
            for k, stage in enumerate(stages, 1):
                try:
                    r = subprocess.run(stage, cwd=work, env=env, capture_output=True, timeout=timeout)
                    caught, text = r.returncode != 0, r.stdout.decode("utf-8", "replace")[-20000:]
                except subprocess.TimeoutExpired:
                    caught, text = True, "시간 초과"
                out[f"{name}_out"] = text
                if caught:
                    out[name], out[f"{name}_stage"] = True, k
                    break
    finally:
        target.write_bytes(original)
    return out


def done_ids(path: Path) -> set[str]:
    if not path.exists():
        return set()
    return {json.loads(l)["id"] for l in path.read_text(encoding="utf-8").splitlines() if l.strip()}


def file_hash(path: Path) -> str:
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()[:16]
