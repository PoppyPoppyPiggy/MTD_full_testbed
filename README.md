# MTD_full_testbed

드론(Damn Vulnerable Drone, DVD-lite) 테스트베드에서 CTI(위협 인텔리전스) 분류 결과로 여러 MTD(이동 표적 방어) 메커니즘을
함께 조절하는 정책을 학습하고, 실제 공격이 도는 폐루프에서 평가하는 연구 코드다.

| 폴더 | 내용 |
|---|---|
| `dvd_lite/dvd_attacks_lpc/` | **현재 코드 전부.** 여기서 시작한다: [README](dvd_lite/dvd_attacks_lpc/README.md) |
| `paper_figures/` | 논문 그림 원본과 생성 코드 |
| `infra_wsl/` | WSL 테스트베드 점검·복구 스크립트 |
| `Damn-Vulnerable-Drone/`, `Damn-Vulnerable-Drone.wiki/` | DVD(서브모듈)와 공격 위키. 공격 기법의 출처다 |
| `dvd_lite/lpc_ui/`, `visualize/` | 옛 웹 화면. 지금 실험에서는 쓰지 않는다 |

자체 시뮬레이션 환경에서만 쓴다. 다른 사람의 장비나 네트워크에 쓰지 않는다.
