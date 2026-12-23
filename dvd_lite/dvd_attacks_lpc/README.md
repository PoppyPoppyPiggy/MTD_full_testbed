# 드론 MTD 테스트베드 (dvd_attacks_lpc)

공격자가 정해진 다단계 시나리오를 실행하는 동안, CTI 분류기가 1초마다 공격 단계를 추정하고, 정책이 9개 MTD 메커니즘의 강도를
함께 정한다. 비용(동반 컴퓨터 CPU, C2 대역폭, 정상 접속 실패, FC 파라미터 쓰기)과 효과는 테스트베드에서 잰 값을 쓴다.

## 데이터가 흐르는 순서

```
공격 실행·캡처  →  1초 창 특징  →  CTI 분류기  →  정책 학습(실측 비용·효과로 재생)  →  폐루프 평가  →  지표·통계
cti/collect_*      cti/build_     cti/train_*      mtd/multi_mtd_ppo.py                 mtd/closed_    tools/*_stats.py
                   windows.py                      ↑ mtd_internal/measure_*             loop.py        tifs/metrics/
```

단계별 실행 파일은 `pipeline/01…10`, 한 번에 도는 전체 실행은 `pipeline/00_run_all.sh`다. 자세한 표는
[pipeline/README.md](pipeline/README.md)에 있다.

## 어디를 고쳐야 하나

| 하고 싶은 일 | 파일 |
|---|---|
| 경로, 주소, 상수, 강도 단계 | `tifs/config.py` (한 곳에만 둔다) |
| 공격 시나리오와 40개 공격 흐름 | `tifs/scenarios.py`, `tifs/flow_graph.py` |
| 공격 도구(공격자 컨테이너 안에서 실행) | `cti/attack_lib.py` |
| 공격이 성공했다고 보는 기준 | `tifs/attacks/success.py` |
| 실행 기록 읽기: 공격 시작 시각, 시도 구간, 무효 사유 | `tifs/run_record.py` |
| 재시도하는 공격자 모델 | 테스트베드 `tifs/scenario_runner.py`, 시뮬레이터 `tifs/attacker/profiles.py` |
| MTD 메커니즘의 실제 동작 | `mtd_internal/multi_mtd.py`, `mtd_internal/dvd_internal_mtd.py` |
| 정책과 시뮬레이터 | `mtd/multi_mtd_ppo.py` |
| 회복탄력성 R, C2 지표 | `tifs/metrics/resilience.py`, `tifs/metrics/network.py` |

전체 파일 지도는 [docs/REPO_MAP.md](docs/REPO_MAP.md), 사전 등록한 평가 기준은 [docs/EVAL_CRITERIA.md](docs/EVAL_CRITERIA.md)에 있다.

## 지키는 규칙

1. **실패는 방어 성공이 아니다.** 비행 준비, 캡처, 판정에 실패한 단계는 `env_error`이고 그 실행은 무효다. 켜지지 못한 MTD는 켜진 것으로 기록하지 않는다.
2. **재지 않은 값은 0이 아니다.** 비용을 재지 않은 강도는 정책이 쓸 수 없고, 기준값이 없는 기법은 학습을 멈춘다.
3. **같은 궤적의 재생은 독립 표본이 아니다.** 에피소드 검정과 궤적 검정이 다르면 궤적 검정을 따른다(EVAL_CRITERIA §1.2).
4. 결과는 저장소 밖 `~/tifs/results`에 쓴다. 모든 결과 JSON에 커밋, 설정 해시, 하니스 버전, `TIFS_*` 변수가 남는다.
5. 옛 코드는 지우지 않고 `archive/<원래 경로>`로 옮긴다. 파일 이름에 버전 꼬리표를 붙이지 않는다.

## 테스트

테스트베드 없이 돈다. torch가 없으면 학습 관련 테스트는 건너뛴다.

```
pip install -r requirements.txt pytest scipy torch
python -m pytest -q tests
```
