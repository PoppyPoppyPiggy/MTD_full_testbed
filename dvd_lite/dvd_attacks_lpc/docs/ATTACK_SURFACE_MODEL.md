# 공격 표면·정찰 모델 (2026-12-23)

코드: `tifs/attack_surface.py`, `mtd/multi_mtd_ppo.py` (`TraceEnv.surface`), CLI `--attack-surface`. 테스트: `tests/test_attack_surface.py`.
기본값(`--attack-surface` 없음)은 등록된 공격자 그대로다. 두 모델을 같은 실행기로 비교할 수 있다.

## 1. 왜 바꾸나
등록된 공격자의 정찰과 식별은 다음과 같다.
- 정찰: nmap 3회. 순서대로 top-251 포트, 고정 서비스 포트 `-sV`, CC 1-65535 `-T5`다 (`cti/attack_lib.py` recon_scan; 실제 폐루프 2의 281/281 런에서 전 포트 스캔 수행, docs/RECON_AS_IMPLEMENTED.md).
- 식별: MAVLink를 **포트 번호**로 고른다. 5760이 없으면 알려지지 않은 가장 낮은 1024 이상 포트를 MAVLink로 본다 (`tifs/testbed.py` unknown_mav_port). 실제 폐루프에서 hop이 효과를 낸 주원인(q_misid = 0.563)이 이 규칙의 산물이다.
- 사전 지식: 정찰 없이 시작하는 흐름(START → mavlink_fingerprint / cc_bruteforce)은 기본 엔드포인트를 쓴다. 시뮬레이터는 이 흐름에서 hop을 무시했다 (정찰 시각 없음 → 낡지 않음).
- 재시도: A2 재스캔은 이동한 포트를 찾았는지와 상관없이 타이밍 경쟁만으로 판정했다.
- CTI: 정찰은 언제나 능동 스캔으로 보였다.

반면 DVD wiki(커밋 61a67e0)의 정찰 시나리오는 다음과 같다.
- Protocol Fingerprinting: MAVLink를 magic byte(0xFE/0xFD)와 sys/comp ID로 식별한다.
- Drone Discovery: `nmap -p 1-16000`. "MAVLink는 임의 포트를 쓸 수 있다"고 적혀 있다.
- Packet Sniffing / Drone GPS & Telemetry Detection: 링크 위의 수동 관찰이다. CC에 패킷을 보내지 않는다.

## 2. 모델
Manadhata & Wing(IEEE TSE 37(3), 2011)의 공격 표면 정의(진입점·채널·데이터)와 Zhuang, DeLoach & Ou(ACM MTD 2014)의 구성 공간 관점(MTD = 공격자 구성 지식을 낡게 함)을 따른다. 표면은 공격자가 알아야 하는 **차원**이고, 각 MTD는 그중 일부를 무효화한다.

| 차원 | 배우는 정찰 (wiki) | 무효화 MTD |
|---|---|---|
| 링크 자격(SSID/채널/PSK) | Wifi Analysis & Cracking | wifi_psk_rot, wifi_chan_hop |
| 호스트 주소 | Drone/CC Discovery, Packet Sniffing | ip_shuffle |
| MAVLink 엔드포인트 | Drone Discovery + Protocol Fingerprinting, Sniffing | mav_port_hop (mav_decoy) |
| 웹/SSH 서비스 | CC Discovery | web_port_hop |
| 텔레메트리 스트림 | GPS & Telemetry Detection | fc_stream_div |

## 3. 프로필 (값마다 출처: measured / literature / assumption)
| 항목 | outsider_active (주) | outsider_wiki_range (민감도) | member_passive |
|---|---|---|---|
| 정찰 | 능동 스캔 | 능동 스캔 | 수동 관찰 |
| 첫 스캔 범위 | 1-65535 (measured, 281/281) | 1-16000 (literature, wiki) | – |
| 재스캔 범위 | 1-65535 (measured) | 1-65535 (assumption) | – |
| 식별 | 지문 (literature) | 지문 | 지문 (트래픽) |
| P(이동한 엔드포인트 학습) | 범위가 hop 범위 [20000,60000)를 덮는 비율 × 실측 full-scan P | 같음 → 첫 스캔 0 | 1 (관찰 지연 경쟁) |
| 사전 지식 | 기본 엔드포인트 (literature, wiki 포트 목록) | 같음 | 같음 |
| 재시도 | 재스캔이 포트를 찾고 타이밍도 이겨야 성공 | 같음 | 관찰 지연 후 |
| CTI | 보임 (measured) | 보임 | 정찰 창 = 같은 런 benign 창 출력 (model) |
| 입장 | outsider (ip_shuffle도 경쟁) | outsider | member (ip_shuffle 면제) |
| 관찰 지연 | – | – | 실측 표본에서 에피소드마다 추출 (`--observe-delay-samples`) |

- 스캔 시간: 실측 full-scan 추가 시간에 스캔 포트 비율을 곱한다 (assumption).
- 지문 식별 프로필은 `--endpoint-ambiguity`와 함께 쓸 수 없다. 오인율 q는 지문 공격자 실측이 들어오면 프로필 파일(`{"base": ..., "identify": "port_number"}`)로 넣는다.

## 4. 남은 측정 (WSL 실험 스레드, 사전 등록 §16)
- 지문 식별 공격자의 q_misid와 스캔 시간
- 정찰 종류별 CTI 탐지율과 지연 (포트 스캔, 지문, -T2 은밀 스캔, 수동)
- 관찰 지연 분포 (재접속 주기별)
- 동기 GCS 재접속 p95. 지금 overlap 3 s 아래로 최대 3.11 s 사례가 있다.

## 5. 한계
- 트레이스 재생이므로, 수동 정찰에서도 이후 창의 CTI 출력은 기록된 런의 값이다. 상태를 가진 분류기라면 이후 출력도 달라졌을 것이다.
- 효과 행렬 중 waypoint_inject × 5개 셀은 무효 판정되어 재측정 중이다 (docs/AUTHENTICITY_AUDIT.md). 그 값으로 학습하지 않는다.
