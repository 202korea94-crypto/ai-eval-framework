"""평가 기록장 — 모든 평가 실행을 한 줄(JSON)씩 덧붙여 남긴다. 지우거나 고치지 않는다(감사 추적).

규칙 (XBRL 에서 손으로 지키던 것을 장치로)
- 평가용(split="eval")은 같은 시스템·버전에 한 번만. 같은 결과를 다시 기록하는 것은 허용(같은 지문 → 그대로 둠)
- 다른 결과로 다시 재려면 allow_rerun=True 와 이유가 필요 — 이유는 기록에 남는다 ('결과를 보고 고쳐서 다시 잰' 흔적)
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import asdict, dataclass, field
from datetime import datetime
from pathlib import Path


class EvalRerunError(RuntimeError):
    pass


@dataclass
class Run:
    project: str
    system: str            # 예: "B1 이월+검색", "AI 7-3.v3"
    version: str           # 지침서·코드 버전
    split: str             # dev | eval
    metrics: dict
    n_items: int
    note: str = ""
    fingerprint: str = ""  # 항목별 결과의 지문 — 같은 결과인지 판단
    at: str = field(default_factory=lambda: datetime.now().isoformat(timespec="seconds"))
    rerun_reason: str = ""


def fingerprint(items) -> str:
    return hashlib.sha256(json.dumps(sorted(map(str, items)), ensure_ascii=False).encode()).hexdigest()[:16]


class Ledger:
    def __init__(self, path: Path):
        self.path = path

    def runs(self) -> list[dict]:
        if not self.path.exists():
            return []
        return [json.loads(l) for l in self.path.read_text(encoding="utf-8").splitlines() if l.strip()]

    def record(self, run: Run, allow_rerun: bool = False, reason: str = "") -> str:
        """반환: '기록함' | '이미 같은 결과가 있음'. 평가용 재측정이 다른 결과면 EvalRerunError."""
        same = [r for r in self.runs() if (r["project"], r["system"], r["version"], r["split"]) ==
                (run.project, run.system, run.version, run.split)]
        if any(r["fingerprint"] == run.fingerprint for r in same):
            return "이미 같은 결과가 있음"
        if run.split == "eval" and same and not allow_rerun:
            raise EvalRerunError(f"{run.project} · {run.system} {run.version} 평가용은 이미 다른 결과로 기록됨 ({same[0]['at']}). "
                                 "결과를 보고 고쳐 다시 잰 것이라면 allow_rerun=True 와 이유를 주세요 — 기록에 남습니다")
        if allow_rerun:
            if not reason.strip():
                raise ValueError("평가용 재측정에는 이유가 필요합니다")
            run.rerun_reason = reason
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(asdict(run), ensure_ascii=False) + "\n")
        return "기록함"
