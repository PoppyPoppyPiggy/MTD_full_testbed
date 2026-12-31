# MTD What / When / How 확장 설계 (DVD 테스트베드)

작성일: 2026-12-15. 문헌 ID는 `docs/LIT_MTD_WHAT_WHEN_HOW_AND_UAV_CTI.md`를 따릅니다. 구현은 `mtd_internal/`, 비용 측정 결과는 `~/tifs/results/internal_mtd_costs.json`에 있습니다.

## 1. 문제: 기존 행동 공간은 네트워크 계층뿐이다

기존 7차원 행동(IP shuffle, port hop, decoy, blacklist, service swap, CTI 강도 등)은 모두 S3 분류의 network 계층에 속합니다. 그런데 DVD 공격 시나리오(DVD wiki)의 대부분은 다음 둘 중 하나입니다.

- **CC의 MAVLink 라우터(tcp 5760)에 붙어서** 명령·파라미터·미션을 주입하는 공격
- **C2 Wi-Fi(WPA2 PSK)** 를 노리는 공격

이런 공격에는 IP나 port를 바꿔도 효과가 약합니다. 공격자가 이미 세션을 잡았거나 DNS 없이 고정 IP를 쓰기 때문입니다. S4는 IoT MTD의 54%가 네트워크 계층에 머문다고 지적합니다.

## 2. What: 움직일 자산 (S3의 5계층)

| 계층 | 자산 | 구현 | 기존/신규 |
|---|---|---|---|
| Network | 가상 IP, 서비스 포트, decoy IP, blacklist | `mtd/iptables_mtd_controller.py` | 기존 |
| Platform (link) | C2 Wi-Fi PSK, 802.11 채널 | `InternalMTD.wifi_psk_rotate`, `wifi_channel_hop` (hostapd SIGHUP + GCS wpa_cli) | 신규 |
| Runtime (application) | MAVLink 라우터 TCP 엔드포인트 | `InternalMTD.mav_endpoint_rotate` (CC netns의 nat REDIRECT, 기존 세션 RST) | 신규 |
| Software / deception | MAVLink decoy 오토파일럿 (가짜 파라미터·ACK, 입력 로깅) | `mavlink_decoy.py` + `mav_endpoint_rotate(decoy=True)` | 신규 |
| Data / control config | FC 텔레메트리 스트림 주기 (SR0_*, 비안전 화이트리스트) | `InternalMTD.fc_stream_randomize` | 신규 |

제외한 항목과 이유:
- **sysid 회전**: ArduPilot SYSID_THISMAV를 바꾸면 GCS(DVD의 stages 스크립트)가 대상 ID를 따라가지 못합니다. 서명이 없는 DVD에서는 공격자가 HEARTBEAT로 새 ID를 바로 알아냅니다(M8). 즉 비용은 크고 효과는 거의 없어서 제외하고, 논문에는 분석 결과로만 적습니다.
- **MAVLink2 서명 키 회전**: DVD drone.parm에는 서명이 없고, mavlink-routerd 2.x는 서명을 검증하지 않습니다. 따라서 "서명 활성화" 자체가 정적 방어 기준선이 됩니다. 이 기준선과 MTD의 비교를 논의(Discussion)에 넣습니다(M3, M4).
- **ROS 토픽 리맵**: CC에서 mavros(ROS 2 humble)가 돌고 있지만 외부에 노출된 ROS 공격 경로가 DVD 시나리오에 없습니다. 향후 과제로 둡니다.

## 3. When: 트리거 (S2의 periodic / event / hybrid + CTI)

| 트리거 | 정의 | 사용하는 행동 |
|---|---|---|
| P (백스톱 주기) | 저빈도 주기, 예: 지상에서 비행 전 1회 + 60 s마다 | mav_endpoint_rotate, fc_stream_randomize |
| E (이벤트) | 비인가 TCP 연결이 5760에 들어옴(CC conntrack), deauth 급증 | mav_endpoint_rotate(+decoy), wifi_channel_hop |
| C (CTI 클래스) | 분류기의 1 s 창 클래스 사후확률 ≥ τ, 클래스별 행동 사전(§5) | 아래 표 |
| 안전 게이트 | 비행 중(armed & alt > 1 m)에는 링크를 끊는 행동(PSK, 채널)을 금지 | wifi_* (`in_flight` 인자) |

시점 선택은 RL이 담당합니다(R1, R2). 행동 벡터에 "no-op"를 두어 "지금 움직이지 않음"도 선택지가 되게 합니다.

## 4. How: 메커니즘

- **shuffling**: 엔드포인트, PSK, 채널
- **diversity**: 스트림 주기
- **deception**: decoy 오토파일럿
- **hybrid**: 엔드포인트 회전 + decoy. 옛 포트로 다시 들어오는 공격자를 가짜 FC로 보냅니다. 공격자는 주입이 "성공(ACK)"했다고 믿지만 실제 FC는 영향을 받지 않고, decoy 로그는 CTI 데이터가 됩니다(U4, U6, U7, R7).

## 5. CTI 클래스 → 후보 행동 사전 (H5 방식, RL은 이 후보 안에서 선택)

| CTI 클래스 (`cti/attack_lib.py`) | kill chain | 1순위 행동 | 2순위 | 근거 |
|---|---|---|---|---|
| recon_scan | Recon | decoy IP / port hop (기존) | mav_endpoint_rotate | S1, U2 |
| mavlink_fingerprint | Discovery | mav_endpoint_rotate + decoy | fc_stream_randomize | U6, U7, U9 |
| cc_bruteforce (웹 UI) | Credential access | blacklist / service swap (기존) | — | S1 |
| param_extract, mission_extract | Collection / Exfil | mav_endpoint_rotate + decoy | — | U6 |
| waypoint_inject, mode_inject | Injection | mav_endpoint_rotate (세션 RST) | decoy | M2, M7 |
| flight_termination | Impact | mav_endpoint_rotate (세션 RST) — 즉시 | — | M2 |
| link_flood | DoS | blacklist (기존) | wifi_channel_hop(지상만) | U3, U12 |
| battery_spoof | Spoofing | mav_endpoint_rotate | — | M7 |
| (Wi-Fi 크래킹, deauth — DVD wiki Wi-Fi 단계) | Initial access | wifi_psk_rotate (지상만) | wifi_channel_hop | M6, D3 |

## 6. 비용 (가정이 아니라 측정값)

Table 5의 c_i(0.020–0.072)는 근거가 없습니다. 이를 `measure_internal_mtd.py`의 측정값으로 바꿉니다.
- **방어자 비용**: GCS가 보는 FC HEARTBEAT 최대 공백(s) / FS_GCS 타이머(5 s)
- **공격자 효과**: 기존 세션이 끊겼는지, 옛 엔드포인트로 재접속해 decoy에 붙었는지, 새 엔드포인트를 찾는 데 필요한 스캔 시간(20000–60000 포트)

측정 결과는 §7에 채웁니다(측정 후 갱신).

## 7. 측정 결과

(측정 후 갱신)
