# agent-factory — AI 에이전트를 같은 방식으로 개발·검토·평가하는 공통 틀

> 계약서 분석 · JET(전표 테스트) · XBRL Checker 를 만들면서 반복한 일 —
> **개발 → 검토 → 테스트 → 평가 → 사람 승인** — 을 도메인과 상관없이 재사용할 수 있게 뽑아낸다.
> 개발 과정은 공통 엔진으로, 평가 기준(정답·허용 오류·도메인 판단)은 도메인별 모듈로 붙인다.

## 지금 있는 것
| 부품 | 위치 | 상태 |
|---|---|---|
| 검토 모듈 ① 코드 읽기 검토자 | `factory/review/reviewer.py` | 완료 — 재현율 측정 F1 |
| 검토자 벤치마크 실행기 | `factory/review/bench.py` | 완료 |
| XBRL 벤치마크 (실제·재구성 버그 5 + 깨끗한 코드 3) | `benchmarks/xbrl/` | 완료 |
| 검토 모듈 ② 실행 기반 검사 (개수 보존·기준 변경 대조) | — | 다음 (F1 교훈) |

## 첫 결과 (F1, `experiments/LOG.md`)
| 검토자 | 재현율 | 실제 버그 2개 | 깨끗한 코드 실행당 지적 |
|---|---|---|---|
| gpt-5.4-mini | 20% | 0/6 | 3.4건 |
| gpt-5.4 | 40% | 0/6 | 2.7건 |

코드를 읽는 AI 검토자는 '설명과 코드가 어긋나는 버그'는 잡지만, **데이터를 돌려 봐야 보이는 버그는 못 잡았다** → 실행 기반 검사가 필요.

## 시작하기 (Windows)
```powershell
python -m venv .venv ; .venv\Scripts\activate
pip install -r requirements.txt
copy .env.example .env        # OPENAI_API_KEY 를 직접 넣기 (채팅·코드에 쓰지 말 것)
python -m pytest -q
python -m factory.review.bench    # 저장본이 있으면 비용 0
```

## 원칙
- 평가 결과를 보고 검토자 지침서를 고치지 않는다 (사례에 맞추는 것이 됨) — 바꾸면 새 벤치마크로 잰다
- 검토자의 지적은 사람이 판정한다 (헛경보와 진짜 버그가 섞여 나온다)
- 도메인 단어는 검토자 지침이 아니라 벤치마크(`meta.json`)에만 둔다
