# 가정·상수 근거 감사 및 DVD 운용 기반 실험 설계

작성일: 2026-12-15 · 대상: TIFS major revision (논문 LaTeX `sections/*.tex`, 코드 `dvd_lite/dvd_attacks_lpc/mtd/*`)
범위: 실험 시나리오·가정·상수의 근거(레퍼런스/실측) 유무, 논문↔코드 정합성, 변인 통제 타당성, DVD 운용 시나리오 기반 재설계.
방향: **재밍(EW)은 주 고려 대상이 아님.** 리비전 요구는 "현실성(realism) + 알고리즘적 개선"으로 보고, EW는 부록/강건성 점검으로 강등한다(§3.9).

> 심사의견 원문 파일은 `paper/` 폴더(PDF, LaTeX zip, Coverletter)에서 찾지 못했다. 아래 "리뷰어 공격 지점"은 원고·코드 대조로 추정한 것이며, 실제 심사의견과 1:1 매핑은 원문 확보 후 해야 한다.

---

## 0. 핵심 요약

1. **결과표의 수치를 현재 코드로 재현할 수 없다.** 논문 Table(Strategy Performance)의 RL-CTI `p_def = 0.945–0.950`은 코드 `rl_environment_v10.py:723`의 `np.clip(p_def, 0.20, 0.80)` 상한(0.8)과 양립할 수 없다. 코드 주석상 κ와 p_base도 논문값에서 "완화"되어 있다(`:713` 0.08→0.05, `:719` 0.25→0.15).
2. **결과(BR·MTTC)는 저자가 정한 상수의 함수**이다. breach는 `p_def` 공식과 단계 전이 확률(0.4/0.5/0.6/0.4, 회귀 0.3/0.4/0.5, mtd_penalty 0.3)로 결정되는데, 이 상수 중 레퍼런스가 있는 것이 없다(등급 C). RL은 이 공식을 최대화하므로 "RL이 이긴다"는 결론이 순환적이다. 이것이 가장 큰 구성 타당도(construct validity) 위협이다.
3. **시간 척도가 세 군데에서 서로 다르다.**
   - seeker는 임무를 35–75분으로 가정한다(`seeker_agent_v09.py:60-61`).
   - trainer는 1 step = 2초, 150 step(5분 임무)으로 가정한다(`rl_train_v10.py:85`).
   - 논문은 T_max = 200 step을 쓰지만 step의 초 단위를 정의하지 않는다.
   - DVD 실측 임무(arm→AUTO 59 waypoint→RTL→disarm)는 **191초**이다. "1 step = 1초, T_max = 200"으로 정의하면 DVD 운용과 자연스럽게 정합한다.
4. **공격면 가정이 실측과 다르다.**
   - 논문은 |M| = 200 IP × 251 port = 50,200을 가정한다.
   - 실측 `nmap --top-ports 251 10.13.0.0/24`에서는 6개 호스트가 응답했다. FC(.2)와 GCS(.4)는 top-251 TCP 포트가 **0개**다(MAVLink 5760/5762/14550은 top-251에 없다).
   - nmap 시간은 T4 29.2초, T3 55.3초다. 코드의 `NMAP_FULL_SCAN_TIME = 60`은 T3과 근사하므로 측정 근거로 바꿔 쓸 수 있다.
5. **DVD 운용 단계(P0 부팅/Wi-Fi 연결 → P1 arm·이륙 → P2 미션 업로드·AUTO → P3 RTL·착륙 → P4 비행 후 분석)를 기준으로 시나리오를 재구성하는 것이 타당하다.**
   - DVD 공격 카탈로그 42종을 단계별 선행조건으로 매핑했다(§6.2).
   - 시나리오는 6개 공격 체인(S1–S6)으로 구성하고, breach를 테스트베드에서 관측 가능한 이벤트로 정의했다(§6.3). 예: FC가 주입된 MISSION_ITEM을 수락함, 비행 중 disarm.
6. **테스트베드 아티팩트 발견:** 공격자 컨테이너에서 게이트웨이 `10.13.0.1:8000`(simulator 관리 API, stage/reset 트리거)과 `:3000`에 도달할 수 있다. 공격자가 실험 제어면을 건드릴 수 있는 상태이므로 실험 전에 차단해야 한다(§2.4).

---

## 1. 등급 기준

| 등급 | 의미 | 리비전 조치 |
|---|---|---|
| **A** | 외부 레퍼런스·표준·공식 문서로 직접 근거 | 인용 명시 |
| **M** | 이번 테스트베드에서 **실측**함 | 측정 절차·값 보고 |
| **B** | 실측 가능하지만 아직 측정하지 않음 | 측정 후 대체 |
| **C** | 저자 설정, 근거 없음("empirically configured", "this work") | 근거 부여 또는 **민감도 분석** 필수 |
| **X** | 논문↔코드 불일치, 또는 계산·논리 오류 | 반드시 수정 |

---

## 2. 이번에 측정한 근거 (M등급 원천)

### 2.1 DVD 실비행 타임라인 (stage2→3→4, MAVLink 텔레메트리 1 Hz 기록)
원자료: `~/tifs/results/dvd_flight_timeline_20261215.jsonl`

| 구간 | 시각 (s) | 내용 | 관측 |
|---|---|---|---|
| P1a arm | 0 → 4.1 | EKF 대기 후 `arducopter_arm()` | armed=True @4.1 s |
| P1b 이륙 | 4.1 → 12.2 | GUIDED, `MAV_CMD_NAV_TAKEOFF` 2.75 m | alt 2.71 m @12.2 s (≈8 s) |
| (hold) | 12 → 27 | 운용자 대기(스크립트 sleep + 단계 간격) | 운용자가 정하는 파라미터 |
| P2a 미션 업로드 | 27 → 32 | `mission_count` + 59× `MISSION_ITEM_INT`, AUTO 전환 | AUTO @31.7 s |
| P2b AUTO 비행 | 32 → 133 | waypoints_circle 59개, 고도 3 m | **101 s**, 평균 대지속도 0.35 m/s (최대 0.57) |
| (loiter) | 133 → 154 | 마지막 WP 유지 | 운용자 파라미터 |
| P3 RTL·착륙 | 154 → 191 | `RTL_ALT` = 275 cm, RTL | disarm @190.7 s (**37 s**) |
| 총계 | **≈191 s** | | 배터리 100→61 % (SITL 모델) |

시사점:
- **에피소드 = DVD 1회 운용(≈190–200 s)**, **1 step = 1 s**로 두면 논문 T_max = 200과 정합한다. 현재 코드의 150 step × 2 s, 35–75분은 모두 버린다.
- 단계별 체류시간이 정해지므로 "어느 단계에서 공격이 개시되는가"를 독립변수로 쓸 수 있다(§6.6).
- 텔레메트리에 `Mode(0xc0)` 하트비트가 섞여 있다(다른 컴포넌트의 HEARTBEAT로 추정). 모드 기반 breach 판정 시 `srcComponent=1`(autopilot)로 필터해야 한다.

### 2.2 FC 파라미터 (drone.parm) — 보안 관련
| 파라미터 | 값 | 의미 |
|---|---|---|
| `FS_GCS_ENABLE` | **0** | GCS 링크 상실 failsafe **비활성**. 링크가 끊겨도 RTL/Land하지 않음 |
| `FS_GCS_TIMEOUT` | 5 s | (비활성이라 무의미) |
| `FENCE_ENABLE` | 0 | 지오펜스 비활성 (geofencing attack 전제) |
| `SYSID_MYGCS` | 255 | sysid 255로 보내는 명령은 GCS로 간주 |
| `ARMING_CHECK` | 1 | |
| MAVLink signing | 없음 | 명령 인증 부재 → injection 공격 전제 |

**정정:** 앞서 만든 EW 모델(`ew/ew_channel.py`)의 `DEAUTH_GCS_FS_P = 0.5`와 `FS_GCS_TIMEOUT_S = 5`는 "GCS failsafe가 동작한다"고 가정했다. DVD 기본 설정은 `FS_GCS_ENABLE = 0`이므로 이 확률은 **0**이 되어야 한다. 이 가정은 FS_GCS_ENABLE ∈ {0, 1}을 운용 조건 변수로 둘 때만 의미가 있다.

### 2.3 정찰 실측 (attacker 10.13.0.240 → 10.13.0.0/24)
| 측정 | 결과 |
|---|---|
| `nmap -n -T4 --top-ports 251` | **29.2 s**, up 6 hosts |
| `nmap -n -T3 --top-ports 251` | **55.3 s** |
| UDP 14550/14540/5501 × 4 hosts | 1.5 s |
| 발견 포트 | .1: 3000, 8000 (호스트 게시 포트) · .3 CC: 22, 554, 3000 · .5 SIM: 8000 · **.2 FC, .4 GCS: 0개** |

시사점:
- `NMAP_FULL_SCAN_TIME = 60 s`(코드)는 "T3, /24, top-251" 조건의 실측 55 s로 근거를 댈 수 있다(등급 C→M). 단, 조건을 명시해야 한다.
- 실제 호스트는 6개뿐이다. "200 IP 풀"은 MTD가 **만들어내는** 가상 공간이지 원래 공격면이 아니다. 논문에서 |M|을 "MTD 적용 후 탐색 공간"으로 재정의해야 한다.
- MAVLink 포트는 top-ports에 없다. 공격자 수준을 확률이 아니라 **지식(포트·프로토콜 사전지식) 유무**로 정의하는 근거가 된다(§6.6).

### 2.4 테스트베드 제어면 노출 (실험 타당성 위협)
- attacker → `10.13.0.1:8000`(simulator mgmt API: `/stage1..5`, `/reset`) 도달 가능. docker 게시 포트가 브리지 게이트웨이에서도 열려 있다.
- 공격자가 실험 진행 자체를 리셋하거나 트리거할 수 있으므로 측정이 오염될 수 있다.
- 조치: 게시 포트를 `127.0.0.1:` 바인딩으로 바꾸거나, `DOCKER-USER` 체인에 `-s 10.13.0.240 -d 10.13.0.1 -j DROP` 규칙을 추가한다. 실험 전 체크리스트에 넣는다.

---

## 3. 상수·가정 감사표

표기: 논문 = LaTeX 원고, 코드 = 현재 브랜치. 파일 경로는 `dvd_lite/dvd_attacks_lpc/mtd/` 기준.

### 3.1 공격자 모델
| 항목 | 논문 | 코드 | 근거 | 등급 | 문제·조치 |
|---|---|---|---|---|---|
| p_disc (L0–L4) | .15/.25/.35/.50/.65 | `seeker_agent_v09.py:73` discovery_rate 동일 | "empirically configured" | **C** | 레퍼런스 없음. → §6.6처럼 **도구·지식 기반 운영 정의**로 바꾸고, 확률은 테스트베드 반복 실측 성공률로 보정 |
| p_exp | .08/.12/.20/.30/.40 | exploit_rate = exploit_success (중복 필드) | 없음 | **C**/X | 두 필드 중복. CVSS Exploitability(AV/AC/PR/UI)나 DVD 공격별 실측 성공률로 보정 |
| κℓ | 1 − 0.08ℓ (본문·결과에서 κ_L4 = 0.68 언급) | `rl_environment_v10.py:713` **1 − 0.05ℓ** ("0.08→0.05 완화") | 없음 | **X** | 결과 해석(§V "κ_L4 = 0.68이라 비용 절감")이 코드와 다름. 하나로 통일 후 재실험 |
| 레벨 명칭·의미 | Script Kiddie…APT | v09: 동일 / `config/seeker_levels.json`: "Mainstream Hacker", "Time-Aware", exploit_prob .3–.85 | json은 Eghtesad et al. GameSec'20 인용 | **X** | json은 `rl_train_v10.py` 등에서 로드됨. **두 개의 공격자 정의가 공존**하므로 어느 쪽이 실험에 쓰였는지 명시 필요 |
| 단계 전이 확률 | 논문에 없음 | `seeker_agent_v09.py:669-735`: 0.4/0.5/0.6/0.4, 회귀 0.3/0.4/0.5·p_def, mtd_penalty 0.3, urgency 0.5 | 없음 | **C** | 논문 미기재 상수가 BR을 직접 결정함. 공개·민감도 분석 필수 |
| stealth/persistence/adaptation/energy_decay | 없음 | 프로파일 내 | 없음 | **C** | 논문 미기재 |
| 상태기계 | S0–S5, S4 Breach, S5 Defended 후 S0 재시작 | 6 phase + DEFENDED 종단 | — | **X** | 다이어그램과 구현 일치시킬 것 |

### 3.2 방어확률·MTD 효과 모델
| 항목 | 논문 | 코드 | 근거 | 등급 | 문제·조치 |
|---|---|---|---|---|---|
| p_base | 0.25 | `P_BASE*0.6` = **0.15** (`:719`) | 없음 | **X** | |
| p_def 범위 | min(1, ·) | **clip [0.20, 0.80]** (`:723`) | — | **X (치명)** | 논문 RL-CTI p_def .945–.950은 코드로 불가능. 결과표 출처 확인 필요 |
| β_D, β_R | 0.15, 0.10 | BETA_CDI, BETA_R | 없음 | C | |
| θ_i, c_i, α_i (7행동) | Table | 코드 표 | "this work" | **C** | c_i는 **측정 가능**(B): 행동별 C2 끊김 시간, 미션 지연 시간으로 대체 (§6.4) |
| γ = 0.7, W = 3, P_hold^base = 0.5 | Appendix | — | 없음 | C | |
| MTD 전달 | 즉시·무손실 | 동일 | — | C | 실제 iptables 재매핑 시 기존 TCP 세션 단절과 C2 공백이 발생함(측정 대상) |

### 3.3 보상
| 항목 | 논문 | 코드 | 등급 | 문제 |
|---|---|---|---|---|
| 형태 | r = r_surv(+1) + r_def∈[−20, 3] − 0.05·C + B_mtd; R_breach −800, R_survive +500 | `:132,1196-1222` w1 25·DES, breach −50, cost −4, cti 20, time 10, scan 12, base 10, (+30 defended) | **X** | 논문 식과 완전히 다름. "|R_breach| = 800 ≫ λc·Cost" 논증(§V)이 코드에 해당하지 않음 |
| DES를 보상에 포함 | 미기재 | w1 = 25·DES | X | **평가 지표를 직접 최적화** → DES 비교는 RL에 구조적으로 유리(§5.2) |
| 스케일 | — | 진단 D3: a ≥ 0.5에서 에피소드 보상 −1.26e6 ~ −2.5e7 (scan 카운터 폭주 6.1e11) | **X** | 이전 문서 `TRAINING_EFFICIENCY_ANALYSIS.md` ①–③ 참조 |

### 3.4 CTI 탐지 모델
| 항목 | 논문 | 코드 | 등급 | 문제·조치 |
|---|---|---|---|---|
| 성능 | 5-class acc 0.74 / macro F1 0.71 | `seeker_agent_v09.py:151-` binary F1 0.79, **balanced acc 0.847** | **X** | 동일 모델의 수치인지 불명 |
| 오탐률 | — | `fp_rate = (1 − 0.73) × 0.3 ≈ 8 %` (`:228`) | **C/X** | Table 기준 정상 recall 0.73이면 FPR = 0.27. ×0.3 축소는 근거 없음 |
| 위협도 | — | 가중합 × severity × **balanced_accuracy** | X | 정확도를 위협 크기에 곱하는 것은 차원상 의미 없음 |
| GPS 이상 | — | `:658-660` EXPLOITATION/PERSISTENCE 단계면 uniform(0.6, 0.9) | **X** | 공격 유형과 무관하게 GPS 신호를 생성함 → 분류가 "gps_injection"으로 편향. 네트워크 공격 체인에서는 GPS 이상이 없어야 함 |
| 분류 방식 | 학습된 RF/XGB/… | 규칙 임계값 + 확률 | X | **대안:** 실제 CTI 모델의 confusion matrix에서 표본 추출하거나, DVD pcap/텔레메트리에 모델을 inline 실행 |

### 3.5 시간·공격면
| 항목 | 논문 | 코드 | 실측 | 등급 | 조치 |
|---|---|---|---|---|---|
| 1 step의 시간 | 미정의 | trainer 2 s (`rl_train_v10.py:85`) | DVD 운용 191 s | **X** | **1 step = 1 s, T = 200** 권장 |
| T_max | 200 | **150** | — | X | |
| 임무 시간 | — | 35–75 min (`seeker:60-61`), mission_duration이 reset마다 동일(진단 D2) | 191 s | **X** | DVD 미션 프로파일로 교체 |
| Nmap 전체 스캔 | — | 60 s (`seeker:59`) | T3 55 s, T4 29 s | C→**M** | 조건 명시 |
| 공격면 | 200 × 251 = 50,200 | `seeker:54-55`; 컨트롤러 VIP 100–199(100개) + decoy 200–249(50개) | 호스트 6, FC/GCS top-251 0포트 | **X** | |M|을 "MTD가 만든 가상 탐색 공간"으로 재정의. 풀 크기는 컨트롤러와 일치시킴 |
| Static MTD 주기 | 8 step | `MTD_SHUFFLE_CYCLE = 30` (`seeker:66`) | — | X | 둘 다 근거 없음. **주기 스윕 후 최적값**을 베이스라인으로(§5.3) |

### 3.6 학습 설정 (Appendix C vs 코드)
| 항목 | 논문 | 코드 (`rl_train_v10.py`) | 일치 |
|---|---|---|---|
| lr, γ, λ, ε, vf coef | 3e-4, .99, .95, .2, .5 | 동일 (`:99-103`) | ✓ |
| entropy | 0.05→0.02 | **0.01 고정** (`:104`) | ✗ |
| 네트워크 | 공유 2×256 + LayerNorm, actor 256→128→7 Tanh | 분리 128×128 tanh (`:108`) | ✗ |
| batch / epochs | 64 / 10 | 64 / 10 (`:112-113`) | ✓ |
| 에피소드 | 2000 (곡선 구간 500 + full 1500) | 2000 | ✓ |
| 커리큘럼 | 5 phase, {0},{0,1},{1,2},{2,3},{1..4} | 4 phase, 다른 구성 (`:117`) | ✗ |
| PPO 정합성 | — | 진단 D1: epoch 0 ratio 평균 2.28, 76 % clip 밖 (logprob 불일치) | **X (버그)** |

### 3.7 베이스라인·평가 설계
| 항목 | 논문 | 코드 | 등급 | 문제 |
|---|---|---|---|---|
| 반복 | 18 시나리오 × L0–L4 × 50 | `run_testbed_mtd_v11.py:101-102` 10 seeds × 50 ep | X | "18 시나리오" 정의가 코드에 없음 |
| Heuristic+CTI | 임계 0.7 | 0.8/0.6/0.3 다단계 | X | 임계값 튜닝 없음 → 허수아비 베이스라인 비판 가능 |
| CER | DES/(1 + 0.3C) (본문 식) / DES/(Cost + ε) (§V) | DES/(cost + 0.01) | X | 논문 내부에서도 두 정의가 혼재 |
| 기대 수치 | DES .712, BR 3.8 % | 스크립트 헤더 "DES = 0.879, BR = 2.8 %, CER = 3.6x" | X | 하드코딩된 목표치 주석은 삭제 권장 |
| 통계 | 평균만 | std 있음 | X | CI·검정·효과크기 없음 |
| 평가 레벨 분포 | 균등 가정 | 진단 D2: 평가 레벨 [3,3,4,0,0,0,0,0,0,0] | **X** | 레벨 샘플링이 균등하지 않아 교란 |

### 3.8 토폴로지 (논문 Table vs 실측)
| 노드 | 논문 | 실측 |
|---|---|---|
| FC 10.13.0.2 | UDP 14550 / TCP 5760 | tcp 5762/5763, udp 5501 (SITL); top-251 0개 |
| CC 10.13.0.3 | — | 22, 554(RTSP), 3000(web), stage1 후 mavlink-routerd tcp 5760 |
| GCS 10.13.0.4 | TCP 3000 | udp 14550만 (Wi-Fi 192.168.13.14) |
| SIM 10.13.0.5 | TCP 5760 | tcp 8000만 |
| Decoy | N_decoy = 4 (본문) / Table 2개(.7, .100) | 코드 DECOYS_CONFIG .100–.103, attacker_config .7/.8 — **live에 없음** |
| 서비스 수 | N_s = 10 (6 real + 4 decoy) | SERVICES_CONFIG .10/.11/.20/.12/.13/.14 — **live에 없음** |

→ 이전 산출물 `tools/network_consistency.py` 결과: ERROR 11, WARN 5, decoy-missing 6.
→ 논문 Table을 **실측 기반으로 다시 쓰고**, 가상 서비스(.10–.20, .100–.103)는 "MTD 컨트롤러가 생성하는 VIP/decoy"로 명시하거나 실제 컨테이너로 띄운다.

### 3.9 EW 모델 (부록 강등)
- 재밍(barrage/spot/sweep/reactive)과 GNSS 재밍은 **주 실험에서 제외**하고 부록의 "통신 열화 조건 강건성 점검"으로 남긴다.
- 유지 가치가 있는 부분은 다음 두 가지다:
  - **Wi-Fi deauth.** S1 체인에서 WPA2 handshake를 획득하는 수단이며, DVD 카탈로그의 "Wireless Deauthentication" 항목이기도 하다. 실측: 손실 54.5 %, 재연결 2.6–2.7 s.
  - **C2 손실/지연 조건.** MTD 비용(C2 공백) 측정의 교란 변수로 통제한다.
- 정정 사항은 `FS_GCS_ENABLE = 0`이므로 GCS failsafe 확률을 0으로 두는 것이다(§2.2).

---

## 4. 리뷰어가 공격할 가능성이 큰 지점 (우선순위)

1. **p_def 결과 재현 불가**: 0.8 상한 vs 보고값 0.95. κ, p_base도 불일치. (§3.2)
2. **순환성**: 결과가 저자 정의 확률식의 함수 → "현실 공격으로 검증되지 않음". (§5.1)
3. **보상 = 평가지표(DES)**: 메트릭 최적화 편향. (§5.2)
4. **보상식 논문≠코드**: −800/+500 vs −50/+10. (§3.3)
5. **시간 척도 불명**: step, 임무 시간, 스캔 시간이 서로 모순. (§3.5)
6. **공격자 수준이 확률값뿐**: 운영 정의·근거 부재, 공격자 정의 두 종류 공존. (§3.1)
7. **CTI 모델이 규칙+난수**: 논문 수치와 다르고 GPS 신호가 인공적. (§3.4)
8. **베이스라인 튜닝 부재**: Static 주기, Heuristic 임계값 미최적화. (§3.7)
9. **통계 부재**: CI, 유의성, 효과크기 없음. 레벨 샘플링 편향. (§3.7)
10. **토폴로지 표와 실제 테스트베드 불일치**, decoy·서비스 미존재. (§3.8)

---

## 5. 변인 조건 타당성 분석

### 5.1 현재 구조의 문제: "결과가 가정에서 바로 나온다"
현재 BR, MTTC, p_def는 모두 다음 경로로 계산된다.

`행동 a → E_curr(θ, α) → p_def(p_base, β, κ) → 전이확률(0.4 … 0.6, 회귀계수) → breach`

이 사슬의 상수 중 외부 근거가 있는 것은 없다(등급 C/X). RL이 이 사슬을 최적화하므로, "RL이 Heuristic보다 BR이 낮다"는 결과는 사실상 "이 공식에서 최적화가 규칙보다 낫다"는 동어반복이다.

**처방(2단 구조):**
- (a) **Simulator**: 학습용으로 빠르게 돌린다. 단, 상수를 테스트베드 실측으로 **보정**한다. 보정 대상은 공격 단계별 소요시간, 공격 성공률, MTD 행동별 C2 공백.
- (b) **Testbed 평가**: 학습된 정책을 DVD에서 실제 공격 체인(S1–S6)과 실제 iptables MTD로 N회 실행한다. breach는 **관측 이벤트**로 판정한다.
- 보고는 sim 결과와 testbed 결과, 그리고 그 **차이(sim-to-testbed gap)**를 함께 한다.

### 5.2 독립·통제·종속 변수 재정의
| 구분 | 현재 | 문제 | 제안 |
|---|---|---|---|
| 독립 1: 방어 전략 | Baseline/Static/Heuristic/RL-CTI | 베이스라인 미튜닝 | + Static(주기 스윕 최적), Heuristic(임계 그리드 최적), **ablation**: RL w/o CTI, RL w/o decoy, RL w/ 랜덤 정책(동일 비용) |
| 독립 2: 공격자 | L0–L4 확률 | 근거 없음 | **운영 정의**(§6.6) + 시나리오 S1–S6 |
| 독립 3: 공격 개시 단계 | 없음 | — | P0/P1/P2 (DVD 운용 단계) |
| 통제 | seed만 | 레벨 분포 편향, 임무 길이 고정 오류 | 동일 미션(59 WP), 동일 SITL 파라미터, 동일 네트워크, **공통 난수(CRN)**: 전략 간 동일 공격자 시퀀스·seed, 레벨 층화 균등 |
| 종속 | BR, DES, CDI, p_def, Cost, CER, MTTC | DES·CDI는 RL 보상 항 → 편향. p_def는 모델 내부값 | **관측 지표 우선**: BR(관측 breach), MTTC(초), 임무 완수율, C2 가용도(%), MTD 비용(C2 공백 s, 미션 지연 s), CTI 탐지 지연(s). DES·CDI는 보조 |

### 5.3 베이스라인 공정성
- **Static MTD**: 주기 k ∈ {5, 8, 15, 30, 60} step을 검증 seed로 스윕하고, 최적 k를 시험 seed에 적용한다. 이것이 논문 8과 코드 30이 다른 문제를 해소한다.
- **Heuristic+CTI**: 임계 τ ∈ {0.3 … 0.9}를 동일하게 그리드 튜닝한다.
- **비용 정합 비교**: 동일 비용 예산에서 BR을 비교한다(Cost–BR 파레토 곡선). CER의 0-비용 왜곡을 피할 수 있다.

### 5.4 통계 보고
- 셀(전략 × 시나리오 × 레벨)마다 n ≥ 30 에피소드를 돌리고, 학습 seed는 ≥ 5개로 한다(학습 분산과 평가 분산을 분리).
- 평균 ± 95 % CI(bootstrap)를 보고한다. 전략 간 비교는 Wilcoxon signed-rank(CRN 쌍)에 Holm 보정을 쓰고, 효과크기는 Cliff's δ를 쓴다.
- 등급 C 상수 상위 10개는 민감도 분석(±50 % one-at-a-time, 또는 Sobol)으로 "결론의 순위가 바뀌는가"를 보인다.

---

## 6. DVD 운용 시나리오 기반 실험 설계

### 6.1 운용 단계 정의 (실측 기반, 1 step = 1 s)
| 단계 | DVD 트리거 | 실측 구간 | 핵심 자산·통신 |
|---|---|---|---|
| **P0** 부팅·연결 | stage1: SITL + mavlink-routerd, GCS Wi-Fi 연결 | (사전) | Wi-Fi WPA2 연결, CC 웹(3000), RTSP(554) |
| **P1** arm·이륙 | stage2 | 0–12 s (+hold) | GUIDED, takeoff 명령, EKF |
| **P2** 미션 업로드·AUTO | stage3 | 27–133 s | MISSION_ITEM 59개, AUTO |
| **P3** RTL·착륙 | stage4 | 154–191 s | RTL_ALT, mode 변경 |
| **P4** 비행 후 | stage5 post-flight | — | 로그·파라미터 다운로드 |

에피소드는 P0 → P4 1회 운용(≈200 s)이다. hold와 loiter 길이는 통제변수로 고정한다(예: 각 10 s).

### 6.2 DVD 공격 카탈로그(42종) → 운용 단계 매핑
"단계"는 공격이 **의미를 갖는** 구간이다. "MTD 영향"은 현재 행동 집합(IP shuffle, port hop, decoy, blacklist, service swap 등 L3/L4 계층)이 그 공격을 방해할 수 있는지를 나타낸다.

| 전술 | 공격 | 단계 | 선행조건 | breach 관측 신호 | MTD 영향 |
|---|---|---|---|---|---|
| Recon | Wi-Fi Analysis & Cracking | P0 (연결 시 handshake) | 무선 근접 | PSK 획득 | ✗ (L2 무선) |
| Recon | Drone / GCS / CC Discovery, Protocol Fingerprinting | P0–P4 | Wi-Fi 또는 내부망 진입 | 엔드포인트 식별 | **✓** (shuffle, decoy) |
| Recon | Packet Sniffing, GPS & Telemetry Analysis | P1–P3 | Wi-Fi 진입 | 텔레메트리 수집 | △ |
| Recon | ROS2 DDS Graph Enumeration | — | ROS2 (lite 미탑재 여부 확인 필요) | — | — |
| Injection | **MAVLink Command Injection** | P1–P3 | FC/라우터 엔드포인트 도달 | FC가 COMMAND_LONG 수락 (ACK) | **✓** (endpoint 이동) |
| Injection | **Flight Mode Injection** | P1–P3 | 동일 | 비인가 mode 변경 | ✓ |
| Injection | **Waypoint Injection** | P2 | 동일 | MISSION_CURRENT/WP 변조 | ✓ |
| Injection | Return-to-Home Override | P2–P3 | 동일 | HOME 위치 변경 | ✓ |
| Injection | GCS Hijacking | P1–P3 | 동일 | sysid 255 사칭 제어 | ✓ |
| Injection | **CC Web UI Brute-Force** → CC Exploitation | P0–P4 | CC:3000 도달 | 로그인 성공 → 셸 | ✓ (port hop, blacklist) |
| Injection | Sensor Data Injection, Camera Gimbal Takeover | P1–P3 | 동일 | 센서값·짐벌 변조 | ✓ |
| DoS | **Denial of Takeoff** | P0–P1 | FC 도달 | arm 실패 | ✓ |
| DoS | **Flight Termination** | P1–P3 | FC 도달 | 비행 중 disarm | ✓ |
| DoS | Communication Link Flooding | P1–P3 | 망 진입 | C2 손실 | △ (blacklist) |
| DoS | Wireless Deauthentication | P0–P3 | 무선 근접 | 연결 단절 (실측 2.7 s 재연결) | ✗ |
| DoS | Geofencing Attack | P2 | FENCE 파라미터 쓰기 | 펜스 위반 | ✓ |
| DoS | GPS Offset Glitching | P1–P3 | SIM/GNSS 접근 | 위치 오차 | ✗ (주 실험 제외) |
| Tampering | Altitude / Battery / Critical-error / Emergency-status Spoofing | P1–P3 | 텔레메트리 경로 진입 | GCS 표시값 위조 | △ |
| Exfiltration | Parameter / Mission Extraction | P0–P4 / P2+ | FC 도달 | PARAM/MISSION 수신 | ✓ |
| Exfiltration | Flight Log Extraction, FTP Eavesdropping | P4 | FC/FTP 도달 | 로그 획득 | ✓ |
| Exfiltration | Camera Feed Eavesdropping, Wi-Fi Client Data Leak | P1–P3 | Wi-Fi 진입 | 스트림 수신 | △ |
| Firmware | Decompile / Modding | 오프라인 | — | — | 범위 외 |

→ **MTD 범위의 정직한 한정(scoping)**:
- 현재 MTD는 L3/L4 계층이다. 따라서 **무선 계층 공격(크래킹, deauth, GNSS)은 방어 대상이 아니다.** 이 공격들은 공격 체인의 "진입 단계"로만 쓴다.
- MTD의 효과는 진입 이후 **발견 → 주입·유출** 구간에서 측정한다.
- 이렇게 한정하면 "왜 MTD가 무선 공격을 막는다고 주장하느냐"는 비판을 피할 수 있다.

### 6.3 공격 시나리오 (공격 체인)
| ID | 체인 | 개시 단계 | breach 정의 (관측 가능) |
|---|---|---|---|
| **S1** 미션 하이재킹 | Deauth → handshake → PSK 크랙 → Wi-Fi 진입 → Drone Discovery → **Waypoint Injection** | P0→P2 | FC가 주입 MISSION_ITEM을 수락하고 MISSION_CURRENT가 주입 WP로 변경 |
| **S2** 비행 중 무력화 | 진입 → Fingerprinting → **Flight Mode Injection / Flight Termination** | P1–P3 | 비인가 mode 변경 또는 비행 중 disarm (HEARTBEAT, srcComp = 1) |
| **S3** 이륙 거부 | 진입 → **Denial of Takeoff** | P0–P1 | stage2 arm 타임아웃(10 s) 발생 |
| **S4** 동반컴퓨터 장악·피벗 | CC Discovery → **Web UI Brute-Force** → CC Exploitation → 라우터 경유 FC 명령 | P0– | CC 셸 획득(1차), 이어서 FC 명령 수락(2차) |
| **S5** 정보 유출 | 진입 → **Parameter / Mission / Log Extraction** | P2, P4 | 파라미터·미션·로그 파일 획득 (기밀성 breach) |
| **S6** 텔레메트리 위조 | 진입 → Battery / Altitude Spoofing → 운용자 오판 유도 | P1–P3 | GCS 수신 값이 위조 값과 일치 (무결성 breach) |

- 각 시나리오는 이미 저장소에 있는 DVD 공격 스크립트(`modules/attacks*`)와 wiki 해법으로 실행 가능하다. 시나리오는 단계 = 운용 단계, 행위 = DVD 카탈로그 항목으로 구성되어 근거가 명확하다.
- **18 시나리오** 주장은 6 체인 × 3 개시 단계(P0/P1/P2)로 재정의하면 숫자와 의미가 모두 정합한다.

### 6.4 비용·시간 지표의 실측 정의
- **MTD 비용 c_i**: 행동 i를 P2 중에 적용했을 때 측정하는 값으로 정의한다.
  - (1) GCS ↔ FC MAVLink 공백 시간(초).
  - (2) 미션 완료 지연(초).
  - (3) CPU/iptables 규칙 수.
  - 현재의 "this work" 값을 이 측정치로 대체한다(C → M).
- **단계 의존 비용**: P1(이륙)과 P3(착륙) 중 C2 공백은 위험이 크므로 비용 가중을 높인다. 이것이 RL이 Heuristic보다 나을 수 있는 **정당한 이유**가 된다(문맥 의존 행동).
- **MTTC**: 공격 개시부터 breach 이벤트까지의 초. 단위가 step이 아니라 초가 된다.

### 6.5 공격자 수준의 운영 정의 (확률 대신 능력으로)
| 수준 | 도구·지식 | 행동 | 근거 |
|---|---|---|---|
| L0 | DVD wiki 해법 그대로, 기본 nmap `--top-ports` | MTD 무시, 재시도 없음 | DVD wiki |
| L1 | + 스크립트 자동화, 재시도 | 실패 시 재스캔 | |
| L2 | + MAVLink 포트·프로토콜 지식(5760/14550 직접 탐색) | MTD 후 재정찰(MTD-aware) | §2.3 (top-ports에 MAVLink 없음) |
| L3 | + 저속 스캔(-T2), decoy 판별(배너·응답 지연) | 탐지 회피 | nmap timing 템플릿 |
| L4 | + 사전 PSK 보유(내부자) 또는 CC 장악 상태에서 시작 | 지속성, 피벗 | MITRE ATT&CK |

- p_disc와 p_exp는 이 정의로 **테스트베드에서 반복 측정한 성공률·소요시간**으로 산출한다(C → M).
- κℓ는 "MTD 적용 시 L 수준의 성공률 감소비" 실측값으로 대체한다.

### 6.6 실험 매트릭스
- **독립변수**:
  - 전략 7개: Baseline, Static*, Heuristic*, RL-CTI, RL w/o CTI, RL w/o decoy, Random 동일비용. (*는 튜닝됨)
  - 시나리오 6개(S1–S6), 개시 단계 3개(P0/P1/P2), 공격자 수준 5개(L0–L4).
- **통제변수**:
  - 미션: waypoints_circle 59 WP, alt 3 m, RTL_ALT 2.75 m.
  - SITL 파라미터: `FS_GCS_ENABLE = 0` 기본. 강건성 조건으로 1.
  - 네트워크 설정, hold/loiter 10 s.
  - 재밍 없음. C2 손실 0 %.
  - 공통 난수(CRN), 공격자 제어면 차단(§2.4).
- **종속변수**:
  - 1차: BR, MTTC(s), 임무 완수율.
  - 2차: C2 가용도, MTD 비용(s), CTI 탐지 지연.
  - 보조: DES, CDI.
- **규모**:
  - sim: 전 조합 × 30 ep × 5 학습 seed.
  - testbed: S1, S2, S4 × P0/P2 × L0/L2/L4 × 4 전략 × 10회.
  - 1회 ≈ 200 s이므로 약 2 × 3 × 3 × 4 × 10 × 200 s ≈ 40 h. 자동화가 필요하다.

---

## 7. 알고리즘 개선과의 연결 (현실성 확보 후)
1. **상태에 운용 단계 추가.** P0–P4 one-hot과 단계 내 경과시간을 넣는다. DVD 텔레메트리(mode, armed, MISSION_CURRENT)에서 바로 얻을 수 있어 관측 가능성 비판이 없다.
2. **제약 강화학습.** 가중합 보상(w1…w6) 대신 "C2 공백 예산"을 제약으로 둔다. 예: Lagrangian PPO로 BR을 최소화한다. 비용 가중치 임의성 문제가 사라진다.
3. **보상에서 평가지표 분리.** 보상은 관측 이벤트(breach, 단계 진척 저지, C2 공백)로만 구성하고, DES·CDI는 평가에만 쓴다.
4. **학습 버그 우선 수정.** `TRAINING_EFFICIENCY_ANALYSIS.md`의 ①–③을 고친다: logprob 불일치(ratio 2.28), scan 카운터 폭주, mission_duration 고정. 그다음 재학습한다.
5. **CTI 입력 현실화.** 규칙 + 난수 대신 실제 CTI 모델을 DVD pcap/텔레메트리 피처(Appendix B 45-D)에 inline으로 실행한다. 최소한 confusion matrix 표본 추출로 바꾼다.

---

## 8. 수정 작업 목록
| 우선 | 대상 | 작업 |
|---|---|---|
| 1 | `rl_environment_v10.py:713,719,723` | κ, p_base, clip을 논문과 일치시키거나 논문을 코드에 맞춤. 결과표 재생성 |
| 1 | 보상 `:132,1196-1222` ↔ 논문 식 | 하나로 통일. DES 보상항 제거 검토 |
| 1 | `rl_train_v10.py:85` / `seeker:59-66` | step = 1 s, T = 200, 임무 = DVD 프로파일 |
| 1 | 테스트베드 | attacker → 10.13.0.1:8000/3000 차단 |
| 2 | `seeker_agent_v09.py:73, 669-735` | 공격자 운영 정의 + 실측 보정. `seeker_levels.json`과 단일화 |
| 2 | `seeker_agent_v09.py:151-353` | CTI 모델 교체. GPS 난수 제거, FPR 정정 |
| 2 | 베이스라인 | Static 주기, Heuristic 임계 튜닝 |
| 2 | 평가 | CRN, 레벨 층화, CI·검정·효과크기 |
| 3 | 논문 토폴로지 표 | 실측 포트로 교체. VIP/decoy 개념 정의 |
| 3 | `ew/ew_channel.py` | `DEAUTH_GCS_FS_P = 0` (FS_GCS_ENABLE = 0), EW는 부록 |

## 부록: 재현 명령
```bash
# DVD 운용 1회 + 타임라인 기록 (GCS 컨테이너에서 MAVLink 1 Hz)
docker exec ground-control-station-lite python3 /tmp/mon.py 300 > flight_timeline.jsonl &
curl -X POST localhost:8000/stage2; sleep 20; curl -X POST localhost:8000/stage3
# (마지막 WP 도달 후) curl -X POST localhost:8000/stage4
# 정찰 시간
docker exec attacker nmap -n -T3 --top-ports 251 -oG - 10.13.0.0/24
```
