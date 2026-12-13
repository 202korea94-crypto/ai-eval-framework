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
| 검토 모듈 ② 실행 기록 (줄별 실행 횟수 → 검토자에게) | `factory/review/trace.py` | 완료 — F2 |
| XBRL 실행 설정 (사례 코드를 실제 데이터로 돌림) | `benchmarks/xbrl/harness.py` | 완료 |
| 검토 모듈 ③ 도메인 불변식 검사 (코드로 숫자 관계 확인) | — | 다음 (F2 교훈) |

## 결과 (`experiments/LOG.md`, XBRL 사례 5개 × 3번)
| 검토자 | F1 코드만 | F2 코드 + 실행 기록 | 실제 버그 E21 (조용한 누락) |
|---|---|---|---|
| gpt-5.4-mini | 20% | 33% | 0/3 → 0/3 |
| gpt-5.4 | 40% | **60%** | 0/3 → **3/3** |

- 코드만 읽는 검토자는 '설명과 코드가 어긋나는 버그'만 잡았다 (F1)
- 실행 기록(줄별 실행 횟수)을 주니 '조용히 버리는' 버그를 맞는 이유로 잡았다 — "880건 중 416건이 개수 보고 없이 버려짐" (F2)
- 의미를 알아야 하는 버그는 여전히 못 잡는다 → 다음: 도메인 불변식 검사
- 한계: F2 는 F1 실패를 본 뒤 같은 사례로 만든 것이라 낙관적. 새 벤치마크에서 다시 잰다

## 시작하기 (Windows)
```powershell
python -m venv .venv ; .venv\Scripts\activate
pip install -r requirements.txt
copy .env.example .env        # OPENAI_API_KEY 를 직접 넣기 (채팅·코드에 쓰지 말 것)
python -m pytest -q
python -m factory.review.bench              # F1 (저장본이 있으면 비용 0)
python -m factory.review.bench --evidence   # F2 (실행 기록 포함)
python benchmarks/xbrl/harness.py           # 실행 기록 다시 만들기 (옆 폴더 xbrl-checker 의 data 필요, 수 분)
```

## 원칙
- 평가 결과를 보고 검토자 지침서를 고치지 않는다 (사례에 맞추는 것이 됨) — 바꾸면 새 벤치마크로 잰다
- 검토자의 지적은 사람이 판정한다 (헛경보와 진짜 버그가 섞여 나온다)
- 도메인 단어는 검토자 지침이 아니라 벤치마크(`meta.json`)에만 둔다
