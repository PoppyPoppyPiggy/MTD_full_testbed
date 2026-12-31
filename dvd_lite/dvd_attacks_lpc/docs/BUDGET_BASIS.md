# 자원 예산의 독립 근거 (BUDGET_BASIS)

작성: 2026-12-26. §38 결과를 보기 전에 커밋한다. PPO 비교 결과에 기대지 않는다.

## 1. 정규화 척도를 물리 단위로

- 시뮬레이터의 예산 b는 자원마다 "b × scale"이다(multi_mtd_ppo.TraceEnv.scale). scale은 메커니즘마다 최대 사용량을 구해 더한 값이다. 비교는 에피소드 평균 사용량으로 한다.
- 교정 표(§38a, runs/s38/inputs/resources_e_sessref.json)로 구한 척도는 아래와 같다(tools/budget_scale_probe.py → runs/budget_basis/scale_sessref.json).

| 자원 | scale (b = 1) | b = 0.5 | 단위 |
|---|---|---|---|
| CC CPU (MTD 추가분) | 0.228 | 0.114 | 테스트베드 호스트 CPU 코어 |
| C2 바이트 (MTD 추가분) | 2,396 | 1,198 | B/s, CC wlan1 rx+tx |
| 정상 사용자 불가용 | 0.446 | 0.223 | 탐침 실패 비율 |

- 교정 전 표의 C2 척도는 15,727 B/s였다. 이 값은 §38a의 기준선 오류에서 나왔다.

## 2. 비용 행의 기준선 세션 감사

- ip_shuffle_move(flight, 수준 0.5, 0.75, 1.0)만 s23_m1 세션에서 쟀다. 나머지는 모두 s26_ec 세션이다. 해당 메커니즘은 mav_port_hop, web_port_hop, mav_decoy, rate_limit, src_quarantine(flight)과 wifi_psk_rot, wifi_chan_hop(ground)이다.
- 감사 결과는 runs/budget_basis/ref_audit.json에 있다.

| 행 | 기준선 세션 (행 수) | C2 추가 (전체 기준선 / 자기 세션) | CC CPU 추가 (전체 / 자기) |
|---|---|---|---|
| ip_shuffle 0.5 / 0.75 / 1.0 | s23_m1 (2) | 10,376 / 15,727 / 14,701 → 0 / 2,396 / 1,370 B/s | 0.027 / 0.037 / 0.053 → 0.025 / 0.035 / 0.051 |
| s26_ec flight 메커니즘 전부 | s26_ec (5) | 0 → 0 | 자기 기준선이 0.0016 낮아서 0.0016씩 더 든다 (예: src_quarantine 1.0: 0.0332 → 0.0348) |
| s26_ec ground (Wi-Fi 메커니즘) | s26_ec (5) | 0 → 0 | 변화 없음 |

- C2 비용이 있는 메커니즘은 ip_shuffle뿐이다. 그 값은 세션 안의 흐름(30.4 → 24.5 kB/s)보다 작아서 0과 구별되지 않는다.

## 3. CC CPU 여유

- **측정값.** 테스트베드 no-MTD CC 부하는 0.060–0.091 코어다(s26_ec flight 5행, ground 5행). MTD를 모두 최대로 켠 추가분은 0.228 코어다.
- **문헌.** NASA 비행 소프트웨어 지침(SWEHB, GSFC-STD-1000 인용)은 평균 CPU 사용률을 PDR 50%, CDR 40%, 비행 30% 이하로 둔다. 판마다 값이 다를 수 있어 현행 판의 표로 확인해야 한다.
- **환산.** CC 코어 하나를 MTD와 임무 소프트웨어가 나눈다고 하면 다음과 같다.
  - 50% 기준: 추가 허용량은 0.5 − 0.09 ≈ 0.41 코어다. 정규화하면 1.8이므로 모든 메커니즘을 최대로 켜도 넘지 않는다.
  - 30% 기준: 0.21 코어, 정규화하면 0.92다.
- **측정하지 않은 것.** 테스트베드 CPU는 데스크톱 x86이다. 실제 동반 컴퓨터(예: Raspberry Pi 급 ARM)는 코어당 성능이 몇 배 낮다. 이 배율을 재지 않았다. 배율이 4라면 30% 기준 허용량은 정규화로 약 0.23이다.
- **결론.** CPU 예산의 근거는 정규화 0.23–1.8 사이 어딘가다. 동반 컴퓨터에서 직접 재기 전에는 하나로 고를 수 없다.

## 4. C2 대역 여유

- **측정값.** 테스트베드 C2는 Wi-Fi(mac80211_hwsim)다. CC wlan1의 no-MTD 트래픽은 13.4–14.8 kB/s다(s26_ec). §33 폐루프 전 구간은 18.4–19.4 kB/s로, 탐침과 공격 반응이 포함된 값이다.
- **문헌.**
  - ArduPilot SiK 텔레메트리 무선의 기본 공중 속도는 64 kbps(약 8 kB/s)다. ECC를 켜면 쓸 수 있는 속도가 절반이 된다. 최대 설정은 250 kbps다.
  - 802.11 최저 속도는 1 Mbps(125 kB/s)다.
- **환산.**
  - SiK 기본 설정에서는 MTD 없이도 테스트베드 트래픽(14 kB/s)이 들어가지 않는다. 이 트래픽 구성은 SiK 링크를 대표하지 않는다.
  - Wi-Fi에서 50% 여유를 두면 전체 62 kB/s다. 그러면 MTD 추가 허용량은 약 45 kB/s, 정규화로 약 19다. C2는 묶이지 않는다.
  - 지금 쓰는 정규화 예산 0.5(1.2 kB/s)는 C2 링크 용량과 관계가 없다. 정규화에서 나온 값일 뿐이다.
- **결론.** Wi-Fi C2 기준으로는 C2 예산이 묶일 근거가 없다. SiK 기준이면 트래픽 구성부터 다시 정해야 한다. 정규화 0.5를 C2에 대한 물리적 제약이라고 쓰면 안 된다.

## 5. 정상 사용자 불가용

- 정규화 0.5는 정상 탐침 실패 22%를 허용한다. 운용 가용성 목표를 95–99%로 잡으면 1–5%이고, 정규화로 0.02–0.11이다. 이 경우 지금 예산보다 엄격하다.
- GCS 장애 대응 시간 FS_GCS_TIMEOUT 5 s를 넘는 C2 공백은 따로 막는다(c2_gap, measure_mtd_resources.py).

## 6. 요약

| 자원 | 근거가 가리키는 예산 (정규화) | 근거의 단단함 |
|---|---|---|
| CC CPU | 0.23–1.8 | 약함. 동반 컴퓨터 성능 배율을 재지 않았다. |
| C2 바이트 | Wi-Fi ≥ 19 (묶이지 않음); SiK는 해당 없음 | 링크 용량은 문헌값이다. 정규화 0.5에는 근거가 없다. |
| 정상 사용자 불가용 | 0.02–0.11 | 가용성 목표를 정해야 한다(문헌 근거 없음). |

- 자원 하나의 예산 0.5를 세 자원에 함께 쓰는 지금의 조건에는 독립 근거가 없다.
- 근거를 세우려면 자원마다 물리 단위로 예산을 정해야 한다. CPU는 동반 컴퓨터 실측이 필요하고, C2는 링크 종류를 정해야 하며, 불가용은 가용성 목표를 정해야 한다.
- 주 조건은 소유자가 정한다.

## 출처

- NASA Software Engineering Handbook, Resource Usage Measurement (GSFC flight software margins 표): https://swehb.nasa.gov/spaces/SWEHBVD/pages/102695805/9.14+Resource+Usage+Measurement
- ArduPilot, SiK Radio — Advanced Configuration: https://ardupilot.org/copter/docs/common-3dr-radio-advanced-configuration-and-technical-information.html
- Holybro, SiK Telemetry Radio V3: https://docs.holybro.com/radio/sik-telemetry-radio-v3
