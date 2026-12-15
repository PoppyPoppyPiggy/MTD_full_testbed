# EW / 사이버 전자전 계층 (네트워크 관점 모사 고도화)

2026-12-15 추가. WSL 커스텀 커널(mac80211_hwsim) + DVD lite `--wifi wpa2` 테스트베드 기준.

## 왜 필요한가 (정합성 문제)

`tools/network_consistency.py` 로 실측한 결과 (전체: `~/tifs/results/network_consistency.json`):

- **C2 평면 불일치**: Wi-Fi 모드에서 MAVLink 는 CC `192.168.13.1` → GCS `192.168.13.14:14550` 로 hwsim 무선(ch 6, WPA2-PSK, 802.11w 꺼짐)을 탑니다.
  MTD 는 전부 유선 브리지 `br-simulator`(10.13.0.0/24) 의 DNAT 를 바꿉니다. MTD 가 실제 C2 경로를 한 번도 건드리지 않습니다.
- RL 환경 `SERVICES_CONFIG` 의 6개 실서비스 주소(10.13.0.10/.11/.12/.13/.14/.20) 는 테스트베드에 하나도 없음. 디코이 6개도 없음.
- iptables 컨트롤러: FC `10.13.0.2:14550/udp`, CC `10.13.0.3:14550/udp`, SIM `10.13.0.5:5501/tcp` 는 리스닝하지 않음
  (실제: FC tcp 5762/5763·udp 5501, CC tcp 22/554/3000/5760(stage1 후)·udp 14540/14560, GCS udp 14550, SIM tcp 8000).
- VIP 풀 10.13.0.200–249 가 attacker(10.13.0.240) 와 겹침 → 셔플된 VIP 가 실 호스트를 가릴 수 있음. RL/컨트롤러 풀끼리도 겹침.
- mavlink-router 엔드포인트 `10.13.0.6:14550` 에 해당 호스트가 없음. 원래 점검 스크립트의 `CC:5760` 은 stage1(SITL) 이후에만 열림.

## 구성

| 파일 | 역할 |
|---|---|
| `ew_channel.py` | 링크 예산 → SINR → 802.11n PER(MCS 0–7, 속도 적응) → MAC 재전송/백오프 → 잔여 손실·지연 → 비컨 손실 해제 → MAVLink GCS failsafe 확률. 재머: barrage / spot / sweep / reactive / pulsed. 프로토콜 공격: deauth(802.11w 유무). GNSS: L1 J/S 와 스푸핑 |
| `ew_testbed.py` | 같은 모델 출력을 실제 테스트베드에 적용: CC wlan1(하향)·GCS wlan2(상향)에 `tc netem`, attacker hwsim 무선으로 **실제 802.11 deauth**. MAVLink 수신률·최대 공백·ICMP·결합 상태를 동시에 측정, `validate` 로 모델 대비 비교 |
| `rl_ew_wrapper.py` | 논문 환경(`MTDEnvironment`) 상속. 상태 17→22(SINR, C2 손실, 링크, GNSS, EW 탐지), 선택적 행동 7→8(802.11h 채널 호핑). MTD 명령은 상향 링크로 전달(전달률 1−loss³), CTI 신뢰도는 하향 손실만큼 감소, deauth→핸드셰이크→사전 PSK→WLAN 거점(p_def×0.65), GNSS 손실·스푸핑, failsafe 페널티. 에피소드마다 새 시드 |
| `../tools/network_consistency.py` | 위 정합성 점검 (root) |

## 사용

```bash
cd ~/tifs/MTD_full_testbed/dvd_lite/dvd_attacks_lpc
python3 ew/ew_channel.py                         # 프리셋 표
curl -s -X POST http://localhost:8000/stage1 &    # SITL + MAVLink router 기동 (C2 트래픽 필요)
sudo python3 ew/ew_testbed.py validate --seconds 10
sudo python3 ew/ew_testbed.py apply barrage_1w ; sudo python3 ew/ew_testbed.py clear
sudo python3 tools/network_consistency.py --json ~/tifs/results/network_consistency.json
python3 ew/rl_ew_wrapper.py                      # EW 시나리오별 sanity rollout
```

## 검증 결과 (2026-12-15, 각 10 s, 결과 JSON: `~/tifs/results/ew/`)

기준선: MAVLink 128 pkt/s, 최대 공백 0.8 s, ICMP 손실 0%, RTT 0.11 ms.

| 시나리오 | 모델 | 테스트베드 측정 |
|---|---|---|
| far_edge (2.5 km) | 단방향 6.9% → 왕복 ≈13.3% | ICMP 15.5%, MAVLink 117 pkt/s |
| sweep 10 W | 0.005% | ICMP 0%, 128 pkt/s |
| barrage 1 W | 상향 100%, 하향 34.5% | ICMP 100%(상향 차단), MAVLink 125→85 pkt/s(−34%) |
| reactive 1 W | 100%, failsafe p=1 | MAVLink 0 pkt/s, 공백 10 s (failsafe 조건) |
| deauth (802.11w 없음) | 실측으로 보정: 손실 0.68, failsafe p 0.5, 재결합 2.7 s | 2회: ICMP 54.5%, 최대 공백 8.2 s / 4.8 s, 재결합 2.58 s / 2.74 s |

한계: hwsim 은 RF 를 모델링하지 않으므로 물리층 재밍은 netem 으로 **모델 값을 주입**한 것입니다. 손실률 일치는 자명하고,
의미 있는 비교는 응용 계층(MAVLink 공백·failsafe) 과 실제 802.11 프레임을 쓰는 deauth 입니다. deauth 보정은 2회 측정이라 잠정값입니다.
더 높은 물리 충실도가 필요하면 wmediumd(hwsim 매체 시뮬레이터, SNR 기반)로 netem 을 대체하는 것이 다음 단계입니다.
