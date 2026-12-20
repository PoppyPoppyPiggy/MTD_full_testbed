# 시뮬레이터–테스트베드 충실도 수정과 문헌 비교군 (2026-12-20)

**탐색적 수정이며 사전 등록 결과는 바꾸지 않는다.** 등록된 수치(`closed_loop_a2_stats.json`: CTI+PPO 102/130, 최선 고정
101/130, McNemar p = 1.0)는 그대로다. 이 문서의 코드는 재학습이나 테스트베드 실행 없이 작성했고, 모든 새 동작은 옵션으로만
켜진다. 옵션을 주지 않으면 기존 실행과 같은 수치가 나온다(기본값 = 등록 모델).

근거 문서: `docs/SIM_REAL_GAP_A2.md`(폐루프 2, 280 run 분해). 아래 번호 (i)–(iv)는 그 문서 §1의 네 가지 구조 원인이다.

## 1. 바꾼 것

| 원인 | 옵션 (`mtd/multi_mtd_ppo.py`) | 코드 위치 | 근거 |
|---|---|---|---|
| (ii) 침해 판정이 다름 | `--breach-rule last_step` | `TraceEnv.step` 끝의 breach 계산 | 테스트베드 공격자는 실패한 단계 뒤에도 계속 간다(`tifs/scenario_runner.py` `run_steps`). 등록 규칙(EVAL_CRITERIA §12)은 마지막 단계의 효과다. 테스트베드 침해의 절반(PPO 51/102, 고정 53/101)이 앞 단계 실패 뒤에 일어났다. |
| (iii) 미끼가 실제로 닿지 않음 | `--decoy-model needs_default_port` | `TraceEnv._no_decoy_contact` | 미끼는 기본 MAVLink 포트만 가로챈다(`mtd_internal/multi_mtd.py`, `REDIRECT --dport MAV_PORT`). 효과 행렬은 메커니즘을 하나씩, 공격자가 5760을 쓴다는 조건에서 쟀다(`measure_mtd_effect.py` `one`). 포트 호핑과 함께 켠 280 run에서 속은 run은 0이었다. |
| (iv) 포트 호핑이 타이밍 경쟁만으로 모델됨 | `--endpoint-ambiguity FILE` (`--timing-model` 필요) | `TraceEnv._ambiguity_stop`, `_retry_ok`, `reset`의 `learned` | 공격자 규칙은 모르는 상위 포트 중 가장 낮은 것을 MAVLink로 고르고(`tifs/testbed.py` `unknown_mav_port`), 웹 UI는 3000에서만 받아들인다(`learned_endpoints`). 두 호핑이 다 켜지면 재스캔의 56 %가 웹 호핑 포트를 MAVLink로 골랐고, 옮겨진 웹 포트는 거의 다시 배우지 못했다(`cc_bruteforce` 1/86). |
| (i) 예측과 캠페인의 조건이 다름 | `--eval-context flight`, `--eval-scenarios ...` | `main`, 보류 평가 run 필터 | 등록 예측은 9개 흐름의 비행·지상 에피소드 평균이었고, 캠페인은 6개 흐름의 비행만 돌렸다. 학습은 그대로 두고 평가 run만 캠페인 조건으로 좁힌다. |

끝점 모호성 파라미터는 `tools/fit_endpoint_ambiguity.py`가 `tools/sim_real_gap_a2.py`의 출력에서 계산한다. 값마다 k, n,
Wilson 95 % 구간을 같이 남긴다.

- `q_misid` = 웹 호핑 포트를 MAVLink로 고른 재스캔 / 전체 재스캔, 두 호핑을 다 켠 두 정책(PPO, 고정)을 합친 값.
  문서의 수치로는 (167 + 161) / (295 + 288) = 0.563.
- `p_web_relearn` = `cc_bruteforce` 최종 성공 / 단계 수 = 1/86 = 0.012.
- 대조군: MAVLink 호핑만 켠 임계값 정책은 모델이 q = 0을 예측하고, 실측도 0/43이다. 이 값은 적합에 넣지 않고 따로 보고한다.

## 2. 바꾸지 않은 것과 이유

- **재시도 시간 비용.** 시뮬레이터는 재시도가 기록된 단계 안에서 즉시 끝난다고 본다. 실측 재스캔은 약 37초였지만, 600초 시간
  예산 때문에 재시도를 포기한 경우는 280 run에서 0번이었다(SIM_REAL_GAP_A2 §3). 결과에 영향이 관찰되지 않아 모델에 넣지 않았다.
  넣으면 CTI가 보는 공격 구간 길이만 달라진다.
- **분기 전환 공격자(`mtd/attacker_env.py` ProfileEnv).** 폐루프 2의 테스트베드 공격자는 분기를 바꾸지 않고 다음 단계로 간다.
  TraceEnv의 A2가 이 행동과 같다. 새 옵션은 TraceEnv에만 있고, `--attacker A2`(ProfileEnv)와 함께 주면 실행을 멈춘다.
- **등록된 결과와 보고서.** 아무것도 다시 세지 않았다.

## 3. 비교군: 문헌 기준

구현이 쉬운 것을 고르지 않고, MTD 게임·강화학습 문헌이 쓰는 비교군에 맞췄다.

| 이 코드의 비교군 | 문헌에서의 대응 | 출처 |
|---|---|---|
| `no_mtd` | 방어 없음(하한) | — |
| `urs_f{budget}` (새로 추가, `urs_policy`) | Uniform Random Strategy (URS): 매 전환 시점마다 설정을 균일 무작위로 고른다 | Sengupta & Kambhampati, BSMG, arXiv:2007.10457; Viswanathan et al., arXiv:2301.09892 §5 |
| `best_feasible_static_f{budget}` | 상태를 보지 않는 최적 정적 전략(S-OPT에 대응). 우리 것은 학습 run에서 탐욕 탐색한 예산 내 최적 강도 벡터이고, 이동 메커니즘은 고정 주기로 움직이므로 시간 기반(주기) MTD이기도 하다 | 같은 두 논문 |
| `best_feasible_threshold_f{budget}` | 사건 기반(반응형) 규칙. 폐루프에 실제 배치한 규칙과 같다 | `mtd/closed_loop.py` |
| PPO without CTI (`--obs-mask cti`) | 관측 제거 절제 실험 | — |

URS 구현: 매 `--urs-epoch` 결정 주기(기본 1, PPO와 같은 제어 주기)마다 각 메커니즘의 강도를 맥락 마스크가 허용하는 강도 중에서
균일하게 뽑고, 배치 PPO와 같은 예산 투영(`project_budget`)을 한 뒤, 그래도 넘치면 가장 많이 쓰는 메커니즘을 끈다. 그래서 모든
창에서 예산을 지킨다. URS의 난수는 평가 호출의 생성기에서 오므로 공격자의 공통 난수(CRN)는 바뀌지 않는다. 쌍 비교
(`paired_vs`)와 공격자 수준 평가(`attacker_levels`)에 URS가 들어간다.

## 4. 순환 위험과 검증 계획

끝점 모호성 파라미터와 미끼 규칙은 폐루프 2 데이터에서 나왔다. 같은 데이터로 수정된 시뮬레이터를 검증하면 표본 내 일치일 뿐이다.
심사에서 사후 조정으로 보이지 않으려면 다음 순서를 지킨다.

1. 표본 내 일치(재학습 없음, 재생만):
   `tools/fit_endpoint_ambiguity.py GAP_JSON AMB_JSON` 다음 `tools/sim_real_gap_a2.py RUN_ROOT OUT --fidelity AMB_JSON`.
   등록 모델과 수정 모델의 예측을 나란히 보고하고, 이것이 표본 내라고 적는다.
2. 표본 외 일치: `fit_endpoint_ambiguity.py --leave-out FLOW`로 흐름 하나를 빼고 적합해 그 흐름을 예측한다(6개 흐름 각각).
3. 민감도: `q_misid`를 0(포트마다 하트비트를 확인해 모호성을 푸는 더 강한 공격자), Wilson 하한, 점추정, 상한으로 바꿔 결론이
   바뀌는지 본다. q = 0은 모호성 효과가 우리 공격자 규칙의 산물일 수 있다는 지적에 대한 답이다.
4. 새 결론에 쓰려면 새로 사전 등록한다: 수정 모델로 재학습, 비교군에 URS 포함, 새 테스트베드 폐루프(조건·표본 수·분석을 실행
   전에 고정). 이 단계는 재학습과 테스트베드 실행이 필요하므로 진행 전에 승인을 받는다.

## 5. 기대 효과 (예측이며 측정이 아님)

- 시뮬레이터 예측이 테스트베드와 가까워질 것으로 본다. 테스트베드 결과를 시뮬레이터 규칙으로 다시 세어도 두 정책은 동률이었고
  (0.392 대 0.369), 두 정책 모두 두 호핑을 공격 내내 켰기 때문에 수정 모델에서도 PPO의 이점은 작거나 없을 것으로 예상한다.
- 원고에서 이 수정은 "시뮬레이터 비교 추정은 이 네 가지 가정에 조건부였고, 그 가정을 실측으로 바꾸면 예측이 이렇게 달라진다"는
  타당성 위협 절의 근거로 쓴다.

## 6. 테스트

`tests/test_sim_fidelity.py` (합성 trace, 테스트베드·학습 없음): 기본값이 등록 모델인지, 각 옵션이 의도한 경우에만 결과를
바꾸는지(마지막 단계 규칙, 미끼와 호핑, 모호성 q = 0/1, MAVLink 호핑만 켠 대조, 웹 포트 재학습), URS가 마스크와 예산을
지키며 실제로 다시 뽑는지. CLI 전체 경로도 합성 입력으로 한 번 실행해 보고서에 `fidelity`, `eval_filter`, `urs_f*`가
기록되는지 확인했다.
