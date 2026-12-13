"""바꾼 뒤 정말 좋아졌나 — 같은 항목에 대한 두 시스템(전·후)의 정답 여부를 짝지어 비교한다.

왜 짝지어 보나: 전체 정확도 두 개(79% vs 72%)만 보면 '우연히 이번 데이터에서 그랬나'를 알 수 없다.
같은 칸에서 'A만 맞음 / B만 맞음'을 세고, 데이터를 다시 뽑았을 때 차이가 얼마나 흔들리는지(부트스트랩)를 본다.

왜 묶음(cluster) 단위로 다시 뽑나: XBRL 은 표 하나의 칸들이 같은 판단(행·열)을 공유하고, JET 적요 검토는 40건씩 한 번에 AI 를 부른다.
칸 하나하나를 독립인 척 다시 뽑으면 신뢰구간이 실제보다 좁아진다(과신). 그래서 표·묶음째로 다시 뽑는다 — 칸 단위 결과도 같이 보여 차이를 드러낸다.

왜 정확 검정도 같이 보나: 엇갈린 건이 적으면(계약서 test2: 4 대 0) 부트스트랩이 과신한다 — 30건을 다시 뽑아도 그 4건이 거의 늘 들어가서
구간 하한이 0 위로 올라간다. 엇갈린 건만 놓고 '동전 던지기였다면 이만큼 한쪽으로 쏠릴 확률'(McNemar 정확 검정)이 5% 미만이어야 한다.
'좋아짐/나빠짐'은 두 조건을 모두 만족할 때만 쓴다.
"""

from __future__ import annotations

import math
import random
from collections import defaultdict
from dataclasses import dataclass


@dataclass(frozen=True)
class Pair:
    id: str
    cluster: str        # 함께 흔들리는 묶음 (표, AI 호출 묶음 …). 모르면 id 와 같게
    a: bool             # 전 (기준 시스템)이 맞았나
    b: bool             # 후 (새 시스템)이 맞았나


def _diff(pairs) -> float:
    return sum(p.b for p in pairs) / len(pairs) - sum(p.a for p in pairs) / len(pairs)


def bootstrap_ci(pairs: list[Pair], by_cluster: bool, n_boot: int = 4000, seed: int = 0, level: float = 0.95):
    rng = random.Random(seed)
    groups = defaultdict(list)
    for p in pairs:
        groups[p.cluster if by_cluster else p.id].append(p)
    keys = list(groups)
    diffs = []
    for _ in range(n_boot):
        sample = [p for k in (rng.choice(keys) for _ in keys) for p in groups[k]]
        diffs.append(_diff(sample))
    diffs.sort()
    lo = diffs[int((1 - level) / 2 * n_boot)]
    hi = diffs[int((1 + level) / 2 * n_boot) - 1]
    return lo, hi


def mcnemar_exact(only_a: int, only_b: int) -> float:
    """엇갈린 건(A만 맞음·B만 맞음)이 반반일 때 이만큼 쏠릴 확률 (양쪽). 엇갈린 건이 없으면 1."""
    n = only_a + only_b
    if n == 0:
        return 1.0
    k = min(only_a, only_b)
    return min(1.0, 2 * sum(math.comb(n, i) for i in range(k + 1)) / 2 ** n)


def paired(pairs: list[Pair], n_boot: int = 4000, seed: int = 0) -> dict:
    """반환: 개수·정확도·차이·'A만 맞음/B만 맞음'·신뢰구간(묶음 단위, 칸 단위)·판정."""
    if not pairs:
        return {"n": 0, "verdict": "비교할 항목 없음"}
    lo, hi = bootstrap_ci(pairs, True, n_boot, seed)
    lo_i, hi_i = bootstrap_ci(pairs, False, n_boot, seed)
    only_a = sum(p.a and not p.b for p in pairs)
    only_b = sum(p.b and not p.a for p in pairs)
    p_exact = mcnemar_exact(only_a, only_b)
    if (lo > 0 or hi < 0) and p_exact < 0.05:
        verdict = ("좋아짐" if lo > 0 else "나빠짐") + " (신뢰구간이 0 을 벗어나고 정확 검정 p < 0.05)"
    elif lo > 0 or hi < 0:
        verdict = f"판단 보류 — 신뢰구간은 0 을 벗어났지만 엇갈린 건이 {only_a + only_b}건뿐 (정확 검정 p = {p_exact:.2f})"
    else:
        verdict = "우연 범위와 구분 안 됨 (신뢰구간이 0 을 포함)"
    return {"n": len(pairs), "clusters": len({p.cluster for p in pairs}),
            "acc_a": sum(p.a for p in pairs) / len(pairs), "acc_b": sum(p.b for p in pairs) / len(pairs),
            "diff": _diff(pairs), "only_a": only_a, "only_b": only_b, "p_exact": p_exact,
            "ci_cluster": (lo, hi), "ci_item": (lo_i, hi_i), "verdict": verdict}


def stability(accs: list[float]) -> dict:
    """같은 입력을 여러 번 돌린 정확도들 → 평균·최소·최대·폭. AI 는 같은 질문에도 답이 바뀐다 (XBRL E19)."""
    return {"runs": len(accs), "mean": sum(accs) / len(accs), "min": min(accs), "max": max(accs), "spread": max(accs) - min(accs)}


def fmt(r: dict, name_a: str, name_b: str) -> str:
    if not r.get("n"):
        return f"{name_a} vs {name_b}: {r['verdict']}"
    p = lambda x: f"{x * 100:+.1f}%p" if abs(x) < 1 else f"{x:+.1%}"
    return (f"{name_a} {r['acc_a']:.1%} → {name_b} {r['acc_b']:.1%} (차이 {p(r['diff'])}) · {r['n']}항목 · 묶음 {r['clusters']}\n"
            f"    {name_a}만 맞음 {r['only_a']} · {name_b}만 맞음 {r['only_b']} (정확 검정 p = {r['p_exact']:.3g})\n"
            f"    95% 신뢰구간  묶음 단위 [{p(r['ci_cluster'][0])}, {p(r['ci_cluster'][1])}]  "
            f"· 칸 단위(독립 가정) [{p(r['ci_item'][0])}, {p(r['ci_item'][1])}]\n"
            f"    → {r['verdict']}")
