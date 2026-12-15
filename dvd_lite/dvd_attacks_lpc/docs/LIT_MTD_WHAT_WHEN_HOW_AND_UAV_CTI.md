# MTD What/When/How 확장 및 UAV CTI 분류기·데이터 확보를 위한 문헌 조사

## 0. 개요

- **조사 일자**: 2026-12-15
- **목적**: IEEE TIFS major revision 대응. (a) DVD(Damn Vulnerable Drone) 테스트베드의 MTD 행동을 네트워크 계층(IP shuffle, port hop, decoy, blacklist, service swap) 밖으로 넓혀, "what / when / how to move" 분류 체계에 맞춰 내부 자산(MAVLink 엔드포인트·sysid, 서명 키, Wi-Fi 자격증명·채널, 컨테이너·소프트웨어 다양성, ROS, FC 파라미터, honey-drone)까지 확장할 근거를 모은다. (b) CTI 공격 분류기와 학습 데이터 확보 방법의 근거를 모은다.
- **방법**: 웹 검색(standard, 결과가 부족한 주제에만 extended)으로 후보를 찾고, arXiv·출판사·기관 저장소·Crossref·DBLP 페이지에서 제목, 저자, 게재처, 연도, DOI/URL을 직접 확인했다. 2021–2026년 문헌을 우선했고, 분류 체계의 기준점이 되는 2017–2020년 고전 문헌은 일부만 넣었다. **페이지에서 서지 정보를 확인하지 못한 논문은 넣지 않았다.** arXiv 프리프린트는 "arXiv"로 표기했고, 게재 예정·투고 중이라는 정보는 arXiv 페이지에 적힌 내용 그대로 옮겼다.
- **주의**:
  - DVD 자체를 다룬 동료 심사 논문은 찾지 못했다. 인용할 때는 GitHub 저장소(D16)를 소프트웨어로 인용해야 한다.
  - "MAVLink sysid/compid 회전", "Wi-Fi PSK/SSID 회전", "ROS 토픽 리맵"을 MTD로 다룬 논문도 찾지 못했다. 이 세 항목은 §7 매핑표에 "근거 문헌 없음(제안)"으로 표시했고, 이것이 본 논문의 신규성 주장 지점이 될 수 있다.
  - 이미 인용된 Cho et al. (IEEE COMST 2020)은 아래 표에서 뺐다.
- **ID 체계**: S(그룹1 서베이), R(그룹2 RL·게임), U(그룹3 UAV·CPS MTD), H(그룹4 내부 자산·호스트 MTD), M(그룹5 MAVLink·Wi-Fi 보안), D(그룹6 UAV IDS·데이터셋)

---

## 1. MTD 분류 체계·서베이 (what/when/how 정의, 특히 "when")

| ID | 저자·연도 | 제목 | 게재처 | DOI/URL | 핵심 내용 | 본 논문에 쓰는 지점 |
|---|---|---|---|---|---|---|
| S1 | Sengupta, Chowdhary, Sabur, Alshamrani, Huang, Kambhampati, 2020 | A Survey of Moving Target Defenses for Network Security | IEEE Communications Surveys & Tutorials, 22(3), 1909–1941 | 10.1109/COMST.2020.2982955 | MTD를 what / when("Timing Function") / how to move로 분류한다. 각 표면을 공격 단계와 연결하고 정성·정량 지표를 정리한다. | what/when/how 3축의 공식 출처. 매핑표의 열 정의와 "공격 단계" 열의 근거 |
| S2 | Jalowski, Zmuda, Rawski, 2022 | A Survey on Moving Target Defense for Networks: A Practical View | Electronics, 11(18), 2886 | 10.3390/electronics11182886 | when을 timer 기반(고정·가변 주기), event 기반(IDS 경보 등), 혼합형으로 나누고, 대부분의 구조가 event 기반임을 보인다. | **when** 축(periodic / event / hybrid)의 정의 근거. CTI 기반 트리거를 event 기반의 하위 유형으로 위치시킬 때 인용 |
| S3 | Sun, Zhu, Fei, Chen, 2023 | A Survey on Moving Target Defense: Intelligently Affordable, Optimized and Self-Adaptive | Applied Sciences, 13(9), 5367 | 10.3390/app13095367 | what을 network / platform / runtime environment / software / data 5계층으로, how를 shuffling / diversity / redundancy / hybrid로 나눈다. 고정 주기 방식의 한계를 들어 event 기반·자기적응형 트리거를 권한다. | **what** 축 계층화(네트워크→플랫폼→런타임→소프트웨어→데이터). 내부 자산 확장을 이 5계층에 맞춰 배치 |
| S4 | Navas, Cuppens, Boulahia Cuppens, Toutain, Papadopoulos, 2021 | MTD, Where Art Thou? A Systematic Review of Moving Target Defense Techniques for IoT | IEEE Internet of Things Journal, 8(10), 7818–7832 | 10.1109/JIOT.2020.3040358 | IoT MTD 32개 기법을 체계적으로 검토했다. 54%가 네트워크 계층이고 64%는 보안 근거가 약하다는 결론이다. | "기존 MTD는 네트워크 계층에 치우쳐 있다"는 문제 제기의 정량 근거. 내부 자산 확장의 동기 |
| S5 | Zhang, Kong, Deng, Tang, Wu, 2025 | Moving target defense meets artificial-intelligence-driven network: A comprehensive survey | IEEE Internet of Things Journal, 12(10), 13384–13397 | 10.1109/JIOT.2025.3533016 | cloud-edge-terminal(AI 기반 네트워크)에서 정찰, 사이드채널, DDoS 위협과 MTD 설계 원칙·분류를 정리한다. | 최신(2025) 서베이 인용. AI 결합 MTD 흐름 속에 본 논문을 위치시킴 |

---

## 2. RL/DRL 기반 MTD 의사결정 (타이밍·선택, 비용 인지, 게임 이론)

| ID | 저자·연도 | 제목 | 게재처 | DOI/URL | 핵심 내용 | 본 논문에 쓰는 지점 |
|---|---|---|---|---|---|---|
| R1 | Li, Zheng, 2019 | Optimal Timing of Moving Target Defense: A Stackelberg Game Model | IEEE MILCOM 2019 | 10.1109/MILCOM47813.2019.9020963 | 기존 연구가 무시해 온 타이밍 문제를 다룬다. 방어자가 이동 전략과 타이밍 전략을 함께 확정하는 Stackelberg 게임이며, 구성별 이동 비용과 공격 소요 시간 분포를 반영한다. | **when** 축의 형식화 근거. "언제 움직일지"를 행동 공간에 넣는 설계(예: no-op/대기 행동)의 정당화 |
| R2 | Li, Shen, Zheng, 2020 | Spatial-Temporal Moving Target Defense: A Markov Stackelberg Game Model | AAMAS 2020 (arXiv:2002.10390) | https://arxiv.org/abs/2002.10390 | 구성 순서(공간)와 전환 시점(시간)을 동시에 결정하는 Markov Stackelberg 게임을 세우고 relative value iteration으로 푼다. | what×when 동시 결정. RL 행동을 (자산, 시점) 쌍으로 정의하는 근거 |
| R3 | Eghtesad, Vorobeychik, Laszka, 2020 | Adversarial Deep Reinforcement Learning Based Adaptive Moving Target Defense | GameSec 2020, LNCS 12513, 58–79 | 10.1007/978-3-030-64793-3_4 | 적응형 MTD를 POMDP로 모델링하고, double oracle과 DRL로 방어자·공격자 정책을 함께 학습한다. | 관측이 부분적인 상황(CTI 경보가 불완전)의 DRL 정식화 근거. 적응형 공격자 평가 설계 |
| R4 | Sengupta, Kambhampati, 2020 | Multi-agent Reinforcement Learning in Bayesian Stackelberg Markov Games for Adaptive Moving Target Defense | arXiv:2007.10457 | https://arxiv.org/abs/2007.10457 | Bayesian Stackelberg Markov Game(BSMG)과 BSS-Q 학습을 제안한다. 공격자 유형이 불확실할 때 MTD 정책을 학습한다. | 공격자 유형(CTI 클래스)을 Bayesian 유형으로 보는 정식화. CTI 분류기 출력을 사후 확률로 정책에 넣는 설계의 근거 |
| R5 | Kim, Yoon, Cho, Kim, Moore, Free-Nelson, Lim, 2022 | DIVERGENCE: Deep Reinforcement Learning-Based Adaptive Traffic Inspection and Moving Target Defense Countermeasure Framework | IEEE Transactions on Network and Service Management, 19(4) | 10.1109/TNSM.2021.3139928 | DRL 기반 트래픽 검사와 주소 shuffling MTD를 묶은 프레임워크다. 탐지 결과가 MTD를 구동한다. | 탐지(분류기)→MTD 연동 구조의 직접 선행 연구. 본 논문의 "CTI→RL→MTD" 파이프라인과 비교 대상 |
| R6 | Huertas Celdrán, Sánchez Sánchez, von der Assen, Schenk, Bovet, Martínez Pérez, Stiller, 2024 | RL and Fingerprinting to Select Moving Target Defense Mechanisms for Zero-Day Attacks in IoT | IEEE Transactions on Information Forensics and Security, 19, 5520–5529 | 10.1109/TIFS.2024.3402055 | 행동 핑거프린팅으로 상태를 표현하고, 온라인 RL로 MTD 기법을 선택한다. 실제 Raspberry Pi에서 C&C, 루트킷, 랜섬웨어로 평가했고 자원 사용량도 보고한다. | **TIFS 동일 저널의 가장 가까운 선행 연구**. "what을 RL로 선택" + 실기기 자원 비용 보고 방식을 본 논문에 적용 |
| R7 | Cao, Liu, Lin, Wang, Xia, 2024 | Deep-Reinforcement-Learning-Based Self-Evolving Moving Target Defense Approach Against Unknown Attacks | IEEE Internet of Things Journal, 11(20), 33027–33039 | 10.1109/JIOT.2024.3423022 | actor-critic DRL MTD다. 허니팟이 신규 공격 트래픽을 잡아 라벨링하면 모델이 이를 학습해 미지 공격에 대응하도록 진화한다. SDN 테스트베드에서 평가했다. | decoy → 데이터 획득 → 분류기·정책 재학습 루프(데이터 확보와 MTD의 결합) 근거 |
| R8 | Bose, Paruchuri, Kumar, 2024 | A Factored MDP Approach To Moving Target Defense With Dynamic Threat Modeling and Cost Efficiency | arXiv:2408.08934 | https://arxiv.org/abs/2408.08934 | 공격자 보수를 미리 정하지 않고, 동적 Bayesian network로 공격 반응을 온라인 갱신한다. 전환 비용을 보상에 넣은 factored MDP다. | 비용 인지(cost-aware) 보상 설계와 동적 위협 모델(CTI 갱신) 근거 |
| R9 | Liu, Tahvildari, 2023 | Using POMDP-based Approach to Address Uncertainty-Aware Adaptation for Self-Protecting Software | arXiv:2308.02134 | https://arxiv.org/abs/2308.02134 | 상태와 모델 파라미터의 불확실성을 함께 다루는 POMDP + Bayesian 학습 기반 MTD 결정 엔진(예비 연구)이다. | 분류기 불확실성(오분류)이 MTD 결정에 미치는 영향을 다룰 때 인용 |
| R10 | Haider, Mali, Nadeem, Paudyal, Ding, Rahman, 2026 | ROAM: Reinforcement Learning Optimized Adaptive Moving Target Defense for Smart Grid | arXiv:2610.12730 (TIFS 투고 중으로 표기) | https://arxiv.org/abs/2610.12730 | DQN이 센서-ID 매핑을 연속으로 재배치하는 CPS MTD다. 기만 비용과 지연에 페널티를 주고, 적응형 SAC 공격자와 HIL(OPAL-RT)로 평가한다. shuffle 실행 시간 18 ms 이하, blind window를 보고한다. | **식별자 재배치(ID remapping)형 내부 MTD의 CPS 사례**. MAVLink sysid/compid 회전 제안의 유사 근거. 적응형 공격자·blind window 평가 방식 참고 |

> 참고: 비용 제약(CMDP) RL을 MTD에 명시적으로 적용한 동료 심사 논문은 이번 검색에서 확인하지 못했다. 비용 인지 정식화는 R1, R8과 매핑표의 운영 비용 열로 대신 뒷받침한다.

---

## 3. UAV / 드론 / 스웜 / CPS MTD (내부 자산 이동 포함)

| ID | 저자·연도 | 제목 | 게재처 | DOI/URL | 핵심 내용 | 본 논문에 쓰는 지점 |
|---|---|---|---|---|---|---|
| U1 | Davanian, Massacci, Allodi, 2017 | Diversity: A Poor Man's Solution to Drone Takeover | PECCS 2017, 25–34 | 10.5220/0006408500250034 | 인증·암호화가 없는 MAVLink를 대상으로, MTD와 소프트웨어(명령어) 다양성을 결합한 저비용 방어를 제안한다. | **MAVLink 수준 내부 자산 MTD의 유일한 직접 선행 연구**. 소프트웨어 다양성 행동의 근거 |
| U2 | Alismail, Whitworth, Al-Rubaye, Tsourdos, James, 2024 | Moving target defence in 6G UAV networks | IEEE/AIAA DASC 2024 | 10.1109/DASC62030.2024.10748746 | UAV 네트워크에 맞춘 IP·포트 호핑 알고리즘을 6G SDN과 결합했고, 시뮬레이션에서 정찰 성공률이 줄었다. | 기존 행동(IP shuffle, port hop)의 UAV 근거. 동시에 "네트워크 계층에만 머무는" 한계를 보여 주는 대조군 |
| U3 | Zhou, Cheng, Du, Chen, Qin, Zhao, 2025 | From Static to Adaptive Defense: Federated Multi-Agent Deep Reinforcement Learning-Driven Moving Target Defense Against DoS Attacks in UAV Swarm Networks | arXiv:2506.07392 (IEEE TCCN accepted로 표기) | https://arxiv.org/abs/2506.07392 | 리더 교체, 경로 변이, 주파수 호핑을 MTD 행동으로 쓰고, MA-POMDP와 연합 정책경사 DRL로 학습한다. | UAV에서 **링크·주파수·역할(리더)을 움직이는** DRL-MTD. 채널 호핑 행동과 다중 에이전트 확장 근거 |
| U4 | Wang, Su, Benslimane, Xu, Dai, Li, 2024 | Collaborative Honeypot Defense in UAV Networks: A Learning-Based Game Approach | IEEE Transactions on Information Forensics and Security, 19, 1963–1978 | 10.1109/TIFS.2023.3318942 | UAV 허니팟이 포획한 공격 데이터를 공유하도록 계약 이론 기반 인센티브를 설계하고, 분산 RL로 계약을 동적으로 최적화한다. | **TIFS 동일 저널**. 허니팟/디코이 → 위협 데이터 획득(CTI) 근거. honey-drone 행동과 데이터 확보 프로토콜 양쪽에 인용 |
| U5 | Wan, Cho, Zhu, Anwar, Kamhoua, Singh, 2024 | Optimizing Effectiveness and Defense of Drone Surveillance Missions via Honey Drones | ACM Transactions on Internet Technology | 10.1145/3701233 | 가짜 취약점을 노출하고 신호를 강하게 송출하는 honey drone이 DoS를 유인한다. A3C DRL로 신호 세기를 최적화하고 임무 성능과 보안의 트레이드오프를 다룬다. | **honey-drone 디코이 텔레메트리** 행동의 직접 근거. 임무 성능을 보상에 넣는 설계 근거 |
| U6 | Chen, Cao, Yu, Yuan, Zhu, 2026 | Mission-preserving protocol defense: An in-situ MAVLink honeypot with benchmark-calibrated thresholds and constant-space logging | Computer Communications, 257, 108613 | 10.1016/j.comcom.2026.108613 | UAV 탑재형 경량 MAVLink 허니팟이다. 핵심 MAVLink 동작을 에뮬레이션해 적대 트래픽을 유인·구분하고, 시작 시 플러딩 임계값을 보정한다. 임무 연산 간섭이 작다고 보고한다. | 컴패니언 컴퓨터 위 **MAVLink 디코이 엔드포인트** 행동의 직접 근거. 런타임 오버헤드 보고 방식 참고 |
| U7 | Vasilomanolakis, Daubert, Boopalan, Mühlhäuser, 2018 | Don't Steal my Drone: Catching Attackers with an Unmanned Aerial Vehicle Honeypot | IEEE/IFIP NOMS 2018 (데모), 1–2 | https://www.athene-center.de/en/research/publications/don-t-steal-my-drone-catching-attackers-with-an-un-1173 | HoneyDrone: Raspberry Pi 기반 중간 상호작용 UAV 허니팟이다. Wi-Fi 위에서 Telnet/SSH/FTP/MAVLink를 에뮬레이션하고, ArduPilot SITL로 현실적인 텔레메트리를 생성한다. | SITL 기반 디코이 텔레메트리 구현 선례. DVD의 SITL을 디코이 인스턴스로 재사용하는 근거 |
| U8 | Li, Chang, Li, Chang, Fisher, Chantem, 2023 | Software and Behavior Diversification for Swarm Robotics Systems | ACM MTD '23 (CCS Workshop) | 10.1145/3605760.3623765 | 스웜 소프트웨어 동질성에는 소프트웨어 다양화로, 논리 결함 악용에는 행동 무작위화로 대응한다. 사회적 힘 모델로 충돌 위험 없는 범위만 무작위화하며, 오버헤드는 약 2%다. | **안전 제약 하의 행동·파라미터 무작위화** 근거. FC 비안전 파라미터 무작위화 행동의 안전 범위 설계 근거 |
| U9 | Griffioen, Weerakkody, Sinopoli, 2021 | A Moving Target Defense for Securing Cyber-Physical Systems | IEEE Transactions on Automatic Control, 66(5), 2016–2031 | 10.1109/TAC.2020.3005686 | 제어 시스템에 확률적·시변 파라미터를 넣어 모델을 아는 공격자를 탐지·격리한다. 보안과 제어 성능 사이의 트레이드오프를 분석한다(시뮬레이션). | FC 파라미터 무작위화의 이론적 근거와 그 **제어 성능 비용** 근거 |
| U10 | Spyros, Chatzimisios, Kavallieros, Tsikrika, Vrochidis, Kompatsiaris, 2026 | A Comprehensive Survey and Taxonomy of Cybersecurity Challenges and Proactive Measures for IoD | ACM Computing Surveys, 58(7) | 10.1145/3785658 | Internet of Drones의 사이버보안 과제와 선제적 대응 수단을 분류한 서베이다. | UAV 분야 최신 서베이(2026). UAV 위협 분류와 선제 방어 위치 설정 |
| U11 | Amorim, Taylor, Kann, Leavens, Harrison, Joneckis, 2025 | UAV Resilience Against Stealthy Attacks | arXiv:2503.17298 (ICUAS'25 게재 예정으로 표기) | https://arxiv.org/abs/2503.17298 | 런타임 모니터링과 seL4 기반 소프트웨어 격리를 결합하고, 레거시 UAV 개조와 MAVLink 보호를 목표로 한다. GCS와 UAV 소프트웨어가 함께 침해된 경우도 다룬다. | 컴패니언 컴퓨터 격리·구획화(컨테이너 이동의 전제) 근거. 정적 격리와 동적 MTD의 대비 |
| U12 | Qi, Zhang, Qi, Peng, 2024 | Deep Reinforcement Learning Based Hopping Strategy for Wideband Anti-Jamming Wireless Communications | IEEE Transactions on Vehicular Technology, 73(3), 3568–3579 | 10.1109/TVT.2023.3324387 | 사용자-재머 상호작용을 MDP로 모델링하고 DQN으로 호핑 채널을 선택한다. 재밍 패턴을 모르는 경우에도 동작한다. | **Wi-Fi 채널 호핑** 행동의 DRL 타이밍·선택 근거(UAV 전용은 아님) |

---

## 4. 내부 자산 / 호스트 수준 MTD (컨테이너, 소프트웨어 다양성, SDN, 기만, ROS)

| ID | 저자·연도 | 제목 | 게재처 | DOI/URL | 핵심 내용 | 본 논문에 쓰는 지점 |
|---|---|---|---|---|---|---|
| H1 | Azab, Mokhtar, Abed, Eltoweissy, 2016 | Toward Smart Moving Target Defense for Linux Container Resiliency | IEEE LCN 2016, 619–622 (arXiv:1611.03065) | https://arxiv.org/abs/1611.03065 | ESCAPE: 호스트 기반 지속 공격에 맞서 Docker/CRIU로 컨테이너를 라이브 마이그레이션하는 정보 기반 MTD다. | **컴패니언 서비스의 컨테이너 간 이전** 행동의 고전 근거 |
| H2 | Li, Hu, Liu, Yang, 2023 | An Optimal Active Defensive Security Framework for the Container-Based Cloud with Deep Reinforcement Learning | Electronics, 12(7), 1598 | 10.3390/electronics12071598 | Kubernetes 위에서 DRL이 마이크로서비스별 MTD "청소 주기"를 정하고, 레플리카 컨테이너를 차례로 파기·재생성한다. 가용성을 위해 순차 실행한다. | 컨테이너 재생성(re-image)의 **when을 DRL로 결정**한 사례. 가용성 제약 하의 순차 실행 설계 근거 |
| H3 | Zhou, Cheng, Du, 2025 | Enhancing Microservice Security Through Adaptive Moving Target Defense Policies to Mitigate DDoS Attacks in Cloud-Native Environments | Future Internet, 17(12), 580 | 10.3390/fi17120580 | MD3QN으로 서비스별 확장·축소를 MTD로 조정한다. 방어 비용과 불필요한 churn에 페널티를 둔다. 인스턴스 이전과 구성 다양화는 향후 과제로 남긴다. | 다차원(서비스별) 행동 공간과 churn 페널티 설계 근거. 이 논문이 남긴 "migration/diversification 미포함" 공백을 본 논문이 메운다고 주장 가능 |
| H4 | Ge, Cho, Kim, Dixit, Chen, 2022 | Proactive Defense for Internet-of-Things: Moving Target Defense With Cyberdeception | ACM Transactions on Internet Technology (arXiv:2005.04220; 최종 DOI 미확인) | https://arxiv.org/abs/2005.04220 | 디코이 노드와 실제 노드를 섞은 SDN IoT 토폴로지를 shuffle한다. 그래프 보안 모델로 공격 복잡도, 시스템 수명, 가용성을 평가한다. | **MTD + 기만(decoy) 결합**의 근거. decoy service·honey-drone과 shuffle을 함께 쓰는 하이브리드 how |
| H5 | Zambianco, Facchinetti, Siracusa, 2024 | A Proactive Decoy Selection Scheme for Cyber Deception using MITRE ATT&CK | Computers & Security (arXiv:2404.12783) | 10.1016/j.cose.2024.104144 | ATT&CK 기법의 전제조건·효과로 공격 그래프를 만들고, 최소 디코이로 공격 경로를 가로채도록 그래프 분할 최적화를 푼다. | **CTI(ATT&CK) 기반으로 디코이/MTD 대상을 고르는(what)** 근거. CTI 클래스 → 행동 사전 매핑 |
| H6 | Farhad, Tahera, Thapa, Dass, Acharya, 2026 | MTD-Playground: An Attacker-Aware Evaluation of SDN-Enabled Network Path Randomization | arXiv:2607.12199 | https://arxiv.org/abs/2607.12199 | SDN 경로 무작위화를 다단계 침입 워크플로 3종으로 평가한다. 10초와 20초 주기에서 공격 성공률, 완료 시간, 컨트롤러 CPU를 측정했고, 종합 점수가 평가 선택에 민감하다고 보고한다. | **고정 주기(when) 선택이 지표 정의에 민감하다**는 근거. 공격자 인지형 평가 설계 참고 |
| H7 | Deng, Xu, Zhou, Zhang, Liu, 2022 | On the (In)Security of Secure ROS2 | ACM CCS 2022 | 10.1145/3548606.3560681 | SROS2의 취약점 4건을 시뮬레이션과 실제 다중 로봇 테스트베드에서 검증했다. 인증서 폐기 완화책이 ROS2 rolling에 반영되었다. | ROS 2 내부 자산(토픽·노드·인증서)이 공격 표면이라는 근거. ROS 토픽 리맵·자격증명 회전 제안의 배경 |
| H8 | Mayoral-Vilches, White, Caiazza, Arguedas, 2022 | SROS2: Usable Cyber Security Tools for ROS 2 | IEEE/RSJ IROS 2022, 11253–11259 | 10.1109/IROS47612.2022.9982129 | ROS 2 보안 도구(키스토어, 접근 제어 정책 등)의 사용성 중심 설계를 다룬다. | ROS 2 자격증명·정책을 회전 대상으로 삼을 때의 구현 기반 |

---

## 5. MAVLink 보안(서명·인증·암호화·공격) 및 드론 Wi-Fi deauth/PMF

| ID | 저자·연도 | 제목 | 게재처 | DOI/URL | 핵심 내용 | 본 논문에 쓰는 지점 |
|---|---|---|---|---|---|---|
| M1 | Koubaa, Allouch, Alajlan, Javed, Belghith, Khalgui, 2019 | Micro Air Vehicle Link (MAVLink) in a Nutshell: A Survey | IEEE Access, 7, 87658–87680 | 10.1109/ACCESS.2019.2924410 | MAVLink 1/2의 프레임 구조, 버전 차이, 서명, 보안 연구를 정리한 첫 기술 서베이다. | sysid/compid, incompat_flags, 서명 필드 등 **MAVLink 내부 자산의 정의** 근거 |
| M2 | Kwon, Yu, Cho, Eun, Park, 2018 | Empirical Analysis of MAVLink Protocol Vulnerability for Attacking Unmanned Aerial Vehicles | IEEE Access, 6, 43203–43212 | 10.1109/ACCESS.2018.2863237 | MAVLink 취약점을 이용한 플러딩·패킷 주입 공격으로 진행 중인 임무를 중단시킬 수 있음을 실험으로 보였다. | 주입·DoS 공격 클래스 정의와 공격 시나리오 설계 근거 |
| M3 | Allouch, Cheikhrouhou, Koubâa, Khalgui, Abbes, 2019 | MAVSec: Securing the MAVLink Protocol for Ardupilot/PX4 Unmanned Aerial Systems | IWCMC 2019, 621–628 | 10.1109/IWCMC.2019.8766667 | ArduPilot에서 AES-CBC, AES-CTR, RC4, ChaCha20을 비교했고, ChaCha20이 가장 효율적이었다. | 정적 암호화의 자원 비용 기준선. MTD(동적)와 암호화(정적)의 보완 관계 논의 |
| M4 | Du, Ge, Wang, Zou, Chang, Fan, 2024 | Exploiting the Vulnerabilities in MAVLink Protocol for UAV Hijacking | SIN 2024 (IEEE) | 10.1109/SIN63213.2024.10871546 | MAVLink v2 메시지 인증·시퀀스 번호 검증의 설계 결함과, Mission Planner 비밀키 갱신·ArduPilot 타임스탬프 검증의 구현 결함을 보였다. 공개키 서명 대응책도 제안한다. | **서명 키 회전(rotation)의 필요성과 위험**(키 갱신 구현 결함, dictionary attack) 직접 근거 |
| M5 | Dixit, Ananthapadmanabhan, Thahsin, Pathak, Kasbekar, Maity, 2025 | A Novel Cipher for Enhancing MAVLink Security: Design, Security Analysis, and Performance Evaluation Using a Drone Testbed | arXiv:2504.20626 | https://arxiv.org/abs/2504.20626 | MAVShield 암호를 실제 Pixhawk/ArduPilot 테스트베드에서 AES-CTR, ChaCha20, Speck-CTR, Rabbit과 메모리·배터리·CPU 기준으로 비교했다. | 비행체 탑재 암호 연산의 **운영 비용 측정 방식** 참고(매핑표 비용 열) |
| M6 | Krasnyánszki, Brassai, Németh, 2024 | UAV weaknesses against deauthentication based hijacking attacks | IEEE SAMI 2024, 493–498 | 10.1109/SAMI60510.2024.10432859 | 802.11 기반 UAV에 deauthentication으로 GCS 링크를 끊은 뒤 탈취했고, 시험한 UAV 3대 중 2대가 탈취 가능했다. | DVD의 WPA2 Wi-Fi 공격(deauth→재연결 탈취) 클래스 근거. Wi-Fi 채널·자격증명 이동 행동의 동기 |
| M7 | Konapalli, Ben Othmane, Tunc, Benchellal, Mudagere, 2025 | Reverse Engineering and Control-Aware Security Analysis of the ArduPilot UAV Framework | arXiv:2512.01164 | https://arxiv.org/abs/2512.01164 | ArduPilot 구조와 제어 모델을 재구성하고, MAVLink 명령 주입·파라미터 변조·센서 스푸핑·예외 처리 약점을 공격 표면으로 분석한다. | ArduPilot **파라미터가 공격 표면**이라는 근거. FC 파라미터 무작위화 행동과 그 안전 범위 논의 |
| M8 | PX4 Development Team (문서) | MAVLink Message Signing | PX4 User Guide (기술 문서) | https://docs.px4.io/main/en/mavlink/message_signing.html | 대칭 공유키라서 서명은 "키 보유 여부"만 증명하고 sysid/compid를 증명하지 않는다. 일부 메시지는 서명 예외이고, **자동 키 회전 메커니즘이 없다**(수동 재프로비저닝). | 서명 키 회전 MTD와 sysid 회전 행동의 **공백 근거**(gray literature로 표기) |
| M9 | ArduPilot Dev Team (문서) | Security (ArduPilot Developer Docs) | ArduPilot 기술 문서 | https://ardupilot.org/dev/docs/security-landing-page.html | 공격 표면을 줄이는 방법으로 미사용 인터페이스 비활성화와 MAVLink2 서명 활성화를 권한다. | DVD 기본 구성의 공격 표면 정의 근거(gray literature) |

> Wi-Fi PMF(802.11w) 관련: deauth 방어에 PMF가 필요하고 WPA2에서는 PMF가 선택 사항이라는 내용은 서베이·특허 수준 출처에서만 확인했고, 동료 심사 UAV 논문으로는 확인하지 못했다. 본문에서는 IEEE 802.11w 표준을 직접 인용할 것을 권한다.

---

## 6. UAV 침입 탐지 / CTI 데이터셋·분류기

| ID | 저자·연도 | 제목 | 게재처 | DOI/URL | 핵심 내용 | 본 논문에 쓰는 지점 |
|---|---|---|---|---|---|---|
| D1 | Whelan, Sangarapillai, Minawi, Almehmadi, El-Khatib, 2020 | Novelty-based Intrusion Detection of Sensor Attacks on Unmanned Aerial Vehicles | ACM Q2SWinet 2020, 23–28 | 10.1145/3416013.3426446 | 비행 로그로 학습한 one-class 분류기로 센서 공격을 탐지하며, 기체에 탑재해 동작한다. | 미지 공격을 위한 novelty/one-class 보조 분류기 근거 |
| D2 | Whelan et al. (Ontario Tech), 2020(최종 갱신 2023-12) | UAV Attack Dataset | IEEE DataPort | 10.21227/00dg-0d12 | PX4 SITL(Gazebo hook) 로그와 실비행(Pixhawk 4, PX4 v1.11.3) 로그(ULOG/CSV)다. GPS 스푸핑, 재밍, MAVLink ping flood를 포함한다. | 텔레메트리 기반 공격 클래스. SITL↔실비행 간 교차 검증 소스 |
| D3 | Hassler, Mughal, Ismail, 2024 | Cyber-Physical Intrusion Detection System for Unmanned Aerial Vehicles | IEEE Transactions on Intelligent Transportation Systems, 25(6), 6106–6117 | https://ieeexplore.ieee.org/document/10368002 | Wi-Fi UAV 테스트베드에서 deauth DoS, replay, FDI, evil twin을 수행하고 사이버(37)·물리(16) 특징으로 IDS를 만들었다. | **DVD(WPA2 Wi-Fi + 텔레메트리)와 가장 비슷한 공개 데이터**. 교차 데이터셋 평가의 1순위 대상 |
| D4 | Hassler, Mughal, Ismail, 2023 | Cyber-Physical Dataset for UAVs Under Normal Operations and Cyber-Attacks | IEEE DataPort | 10.21227/6f22-py65 | D3의 공개 데이터다. 2025년 DataPort 댓글에 따르면 GitHub 업로드본에는 사이버 특징만 있을 수 있다. | 사용 전 파일 구성 확인 필요(§8) |
| D5 | Jeong, Park, Seo, Yoo, Kim, 2021 | MUVIDS: False MAVLink Injection Attack Detection in Communication for Unmanned Vehicles | NDSS AutoSec 2021 | 10.14722/autosec.2021.23036 | GCS에서 MAVLink 메시지 ID 시퀀스를 LSTM으로 모델링한다(라벨 있을 때 이진 분류, 없을 때 다음 메시지 예측). SITL과 HITL 양쪽에서 거짓 주입 3종을 탐지했다. | **MAVLink 메시지 ID 시퀀스 특징**과 SITL/HITL 이중 검증 프로토콜 근거 |
| D6 | HCRL, Korea University | MAVLink Message ID Sequence Dataset | 데이터셋 페이지 | https://sites.google.com/hksecurity.net/hcrl/Datasets/mavlink-message-id-sequence-dataset | HITL UAV-GCS 트래픽에서 MAVLink 패킷만 남기고 메시지 ID 시퀀스를 추출했으며 공격 구간이 라벨링되어 있다. | 시퀀스 기반 분류기의 사전학습·교차 평가용 |
| D7 | Park, Park, Kim, 2020 | Unsupervised Intrusion Detection System for Unmanned Aerial Vehicle with Less Labeling Effort | WISA 2020, LNCS 12583 | 10.1007/978-3-030-65299-9_4 | HITL MAVLink 로그(정상, DoS, GPS 스푸핑)로 라벨 부담을 줄인 비지도 IDS를 만들었다. 공격 시작·종료 타임스탬프로 라벨링한다(IEEE DataPort "HITL UAV DoS & GPS Spoofing Attacks on MAVLink" 데이터 사용). | 타임스탬프 구간 라벨링 프로토콜과 라벨 효율 근거 |
| D8 | Kim, Song, Kwon, Kim, Yoo, Kim, 2022 | UAVCAN Dataset Description | arXiv:2212.09268 | https://arxiv.org/abs/2212.09268 | PX4 드론 테스트베드의 UAVCAN 버스에서 flooding, fuzzing, replay 공격을 10개 시나리오로 수집했다. | 기체 내부 버스 계층 데이터. 본 논문의 범위(네트워크·MAVLink) 밖임을 명시할 때 인용 |
| D9 | Mishra, Bhargava, Liu, Islam, 2026 | UAV-CAS: A Calibrated Digital-Twin Dataset for Intrusion Detection in UAV Swarm Networks | arXiv:2606.17845 (데이터 DOI 10.21227/zgrg-z865) | https://arxiv.org/abs/2606.17845 | AERPAW 측정으로 보정한 Containernet 디지털 트윈에서 99,492개 플로우, 1,024개 구성을 만들었다. DoS/DDoS/blackhole/wormhole/replay와 스텔스 공격이 있다. 이진 탐지는 0.98을 넘지만 클래스별 F1은 스텔스에서 크게 떨어진다. | **컨테이너 기반 트윈 + 실측 보정** 데이터 생성 방법론 근거. 스텔스 공격의 클래스별 성능 보고 필요성 |
| D10 | Islam, Mahmoud, Sheltami, 2025 | AI-Enhanced Intrusion Detection for UAV Systems: A Taxonomy and Comparative Review | Drones, 9(10), 682 | 10.3390/drones9100682 | UAV 데이터셋을 정리하고 공백을 지적한다: 실데이터 부족, 클래스 불균형, 스크립트 기반 약한 라벨, 낮은 시뮬레이션 충실도, 일반 IDS 데이터(NSL-KDD, CICIDS2017)의 부적합, 교차 데이터셋 검증 부재. | **데이터 확보 프로토콜 설계의 체크리스트** 근거 |
| D11 | Panda, Guo, 2025 | Generative Adversarial Evasion and Out-of-Distribution Detection for UAV Cyber-Attacks | IEEE SMC 2025 | 10.1109/SMC58881.2025.11343517 | 조건부 GAN으로 UAV 공격(DoS, FDI, MITM, replay)을 정상으로 오분류시키는 회피 샘플을 만들고, CVAE NLL로 OOD를 탐지한다. | CTI 분류기의 **적대적 견고성·OOD 평가** 근거 |
| D12 | Attaullah, Khan, Alam, Su'ud, Kaushik, 2026 | RoboLSTM-IDS: multi-dataset evaluation of deep learning framework for UAV network | PeerJ Computer Science, 12, e3500 | 10.7717/peerj-cs.3500 | T-ITS(=D3), CICIDS-2017, UNSW-NB15와 CTGAN 증강본으로 다중 데이터셋 평가를 했다. | 다중 데이터셋 평가 관행과 D3 데이터의 재사용 사례 |
| D13 | Rahimi, Girstein, Malits, Mendelson, 2025 | SCART: Simulation of Cyber Attacks for Real-Time | SIMULTECH 2025, 27–38 (arXiv:2304.03657) | 10.5220/0013505200003970 | Gazebo/AirSim/jMAVSim(PX4)에서 신뢰성 이벤트(센서 고장)와 사이버 공격을 섞어 ML 학습·평가용 시계열 데이터를 생성하며, 공격 구성은 2,048개다. 코드가 공개되어 있다. | **고장과 공격을 함께 넣어 오탐을 줄이는** 데이터 생성 설계 근거 |
| D14 | Sharma, Vaddhiparthy, Goparaju, Gangadharan, Kandath, 2024 | Attention Meets UAVs: A Comprehensive Evaluation of DDoS Detection in Low-Cost UAVs | arXiv:2406.19881 | https://arxiv.org/abs/2406.19881 | Wi-Fi 저가 UAV의 컴패니언 컴퓨터에서 TCP/ICMP 플러딩을 탐지하는 모델을 평가했다. | **컴패니언 컴퓨터 탑재 탐지기**의 자원 제약 근거(DVD 컴패니언과 같은 위치) |
| D15 | Tufekci, Tunc, 2026 | Context-Aware Operational Security for Autonomous Drones | arXiv:2609.19021 | https://arxiv.org/abs/2609.19021 | 미션 컴퓨터에서 LSTM으로 센서 데이터·명령 이상을 탐지한다(GPS 스푸핑, MITM, replay, DoS). 자원·전력 사용량을 보고한다. | 온보드 탐지의 전력 비용 보고 방식 참고 |
| D16 | Aleks (nicholasaleks) | Damn Vulnerable Drone | GitHub (오픈소스 소프트웨어) | https://github.com/nicholasaleks/Damn-Vulnerable-Drone | ArduPilot/MAVLink 기반의 의도적 취약 드론 시뮬레이터이며 Docker 컨테이너로 구성된다. | 본 논문 테스트베드. 동료 심사 논문이 없으므로 소프트웨어로 인용 |

---

## 7. What/When/How 확장 매핑 (DVD 테스트베드 후보 MTD 행동)

열 정의: **What** = 움직이는 자산·계층(S3의 5계층 기준), **When** = 트리거(P: 주기 / E: 이벤트 / C: CTI 기반; S2, R1, R2 기준), **How** = 메커니즘(shuffling / diversity / redundancy / deception; S1, S3 기준). "공격 단계"는 정찰(Recon), 탐색(Discovery), 주입·탈취(Injection/Hijack), 지속(Persistence), 유출(Exfiltration)로 표기한다.

| MTD 행동 | What (자산/계층) | When (권장 트리거) | How (메커니즘) | 비행 중 운영 비용·위험 | 교란하는 공격 단계 | 근거 문헌 ID |
|---|---|---|---|---|---|---|
| IP shuffle (기존) | 네트워크 / 컴패니언·GCS 주소 | P + C(정찰 탐지 시 즉시) | Shuffling | GCS 세션 재수립, heartbeat 손실 시 FC failsafe(RTL) 위험. 짧은 주기일수록 링크 단절이 누적됨 | Recon, Discovery | S1, S2, U2, R5, H6 |
| Port hopping (기존) | 네트워크·전송 / 서비스 포트 | P + C | Shuffling | 클라이언트(GCS, 웹 UI) 동기화 필요. 비동기 시 서비스 단절 | Recon, Discovery | S1, S2, U2 |
| Decoy service (기존) | 네트워크·응용 / 가짜 서비스 | C(정찰·스캔 탐지 시 활성화) | Deception | CPU·메모리 부하가 작음. 실제 서비스와 혼동되지 않도록 격리 필요 | Recon, Discovery, (Injection 유인) | H4, H5, R7, U4 |
| MAVLink 엔드포인트·포트 회전 (컴패니언 mavlink-routerd UDP/TCP 엔드포인트) | 응용 / MAVLink 라우팅 엔드포인트 | C(MAVLink 스캔·비인가 연결 탐지) + P(저빈도) | Shuffling | GCS·컴패니언 앱이 새 엔드포인트로 재연결해야 함. 재연결 공백 동안 텔레메트리 손실 → FC GCS-failsafe 타이머 안에서 끝내야 함 | Recon, Discovery, Injection | 근거 문헌 없음(제안). 포트 호핑 일반 근거만 있음: U2, S1 |
| MAVLink sysid/compid 회전 | 응용 / MAVLink 식별자(FC SYSID_THISMAV, 컴패니언 compid) | C(주입·하이재킹 징후) | Shuffling (식별자 재배치) | 정당한 GCS·컴패니언이 새 ID를 따라가야 함. 미러링 실패 시 명령 거부·임무 중단 위험. 서명이 ID를 인증하지 않아 단독으로는 약함(M8) | Discovery(대상 ID 식별), Injection | 근거 문헌 없음(제안). 유사 사례: R10(CPS 센서-ID 재배치), 배경: M1, M8 |
| MAVLink2 서명 키 회전 | 응용·암호 / 공유 서명 키 | P(저빈도) + C(키 노출·dictionary 시도·재전송 징후) | Shuffling (자격증명 회전) | 키 불일치 시 서명된 패킷이 거부되어 링크가 손실됨. 자동 회전 메커니즘이 없어 out-of-band 재프로비저닝 필요(M8). SITL 5760 포트처럼 서명 예외 경로가 있음 | Injection, Hijack, (replay) | M4, M8, M1, M9 |
| Wi-Fi PSK/SSID 회전 | 링크 / WPA2 자격증명·SSID | C(deauth 폭주, evil twin, 오프라인 크래킹 징후) | Shuffling (자격증명 회전) | GCS 재연결 공백(수 초). 비행 중이면 링크 손실 failsafe 위험이 가장 큼 → 지상·호버링 상태로 제한 권장 | Recon(sniffing), Injection(재연결 탈취), Exfiltration | 근거 문헌 없음(제안). 위협 근거: M6, D3 |
| Wi-Fi 채널 호핑 | 링크·물리 / 802.11 채널 | C(재밍·deauth 탐지) + P | Shuffling (주파수 호핑) | AP·스테이션 채널 전환 공백(CSA 사용 시 감소). PMF가 없으면 deauth 자체는 막지 못함 | Recon(sniffing 위치 고정), DoS/재밍, deauth 기반 탈취 | U3, U12, M6 |
| 컴패니언 서비스의 컨테이너 간 이전 (웹 UI, RTSP, 라우터) | 런타임·플랫폼 / Docker 컨테이너 | C(침해 징후·지속성 의심) + P(청소 주기) | Shuffling + Redundancy (라이브 마이그레이션 / 재생성) | 이전 중 서비스 중단(RTSP 끊김). mavlink-routerd를 옮기면 비행 링크에 영향 → 비핵심 서비스 우선, 순차 실행 | Persistence, Exfiltration, (Injection 거점 제거) | H1, H2, H3 |
| 컨테이너 이미지·소프트웨어 다양성 교체 | 소프트웨어 / 서비스 구현·바이너리·버전 | C(특정 CVE·익스플로잇 클래스 탐지) | Diversity | 기능 동등성 검증 비용, 이미지 저장 공간. 다양화된 구현 간 동작 차이로 인한 오류 위험 | Injection(익스플로잇 재사용 차단), Persistence | U1, U8, H2, S3 |
| ROS(2) 토픽·노드 리맵 | 응용 / 미들웨어 이름 공간 | C | Shuffling (이름 공간 재배치) | 모든 구독자·발행자 재구성 필요. DVD 기본 구성에 ROS가 없다면 해당 없음 | Discovery(토픽 열거), Injection(토픽 위조) | 근거 문헌 없음(제안). 배경: H7, H8 |
| Honey-drone 텔레메트리 디코이 (SITL 인스턴스로 가짜 MAVLink 스트림 송출) | 응용 / 가짜 기체·텔레메트리 | C(정찰·MAVLink 스캔 탐지) | Deception | 추가 SITL 컨테이너의 CPU 부하. 실제 GCS가 디코이와 혼동하지 않도록 sysid 분리 필요 | Recon, Discovery, Injection 유인, CTI 데이터 수집 | U5, U6, U7, U4, H4 |
| FC 비안전 파라미터 무작위화 (예: 텔레메트리 스트림 주기, 비핵심 로그·보조 설정) | 플랫폼·제어 / ArduPilot 파라미터 | C (+ 안전 범위 내에서만) | Diversity (파라미터 무작위화) | 가장 위험함. 비행 안정성 파라미터(PID, EKF, failsafe)는 반드시 제외하고 화이트리스트로만 허용. 제어 성능 트레이드오프(U9) | Discovery(파라미터 fingerprinting), Injection(파라미터 변조 효과 예측 방해) | U9, U8, M7 |

**설계 메모(문헌 기반)**
- **when**: 고정 주기만 쓰면 자원 낭비 또는 공격 기회가 생긴다(S2, S3). 본 논문은 "C(CTI 기반)"를 event 기반의 특수형으로 정의하고, 주기형은 저빈도 백스톱으로 둔다. 타이밍 결정을 행동에 포함하는 근거는 R1, R2다.
- **what 선택**: CTI 클래스(ATT&CK 기법)에 따라 행동 후보를 좁히는 사전 매핑(H5)을 쓰고, RL은 그 후보 안에서 선택하게 한다(R6).
- **비용**: 비행체는 링크 단절이 곧 안전 사건(failsafe)이므로, 보상에 "링크 공백 시간 / GCS failsafe 타이머" 비율을 페널티로 넣을 것을 권한다(R8의 전환 비용, H3의 churn 페널티와 같은 형식).

---

## 8. CTI 데이터 확보

### 8.1 사용 가능한 공개 데이터셋

| 데이터셋 (ID) | 모달리티 | 라벨 / 공격 클래스 | 제공 특징 | DVD와의 정합성 | 주의 |
|---|---|---|---|---|---|
| Cyber-Physical Dataset for UAVs (D4, 논문 D3) | Wi-Fi 네트워크(사이버) + 물리 텔레메트리 | 정상, deauth DoS, replay, FDI, evil twin | 사이버 37개, 물리 16개 | **높음**: WPA2 Wi-Fi 기반 GCS 링크 | GitHub 본에 사이버 특징만 있을 수 있음(DataPort 댓글). 사용 전 확인 |
| UAV Attack Dataset (D2, 논문 D1) | PX4 비행 로그(ULOG/CSV), SITL + 실비행 | GPS 스푸핑, 재밍, MAVLink ping flood | 센서·상태 로그 | 중간: 자동비행장치가 PX4(DVD는 ArduPilot) | 데이터셋 설명상 시뮬레이션 데이터의 정확도가 낮음. 실비행 로그 우선 |
| MAVLink Message ID Sequence (D6, 논문 D5) | MAVLink 메시지 ID 시퀀스(HITL) | 정상 / 거짓 주입 | 메시지 ID 시퀀스 | 높음: MAVLink 계층 | 페이로드 특징 없음 |
| HITL UAV DoS & GPS Spoofing on MAVLink (IEEE DataPort, D7에서 사용) | HITL MAVLink 로그 | 정상, DoS, GPS 스푸핑(시작·종료 타임스탬프) | 텔레메트리 필드 | 중간 | 공격 구간이 짧음(DoS 11초 사례) → 불균형 |
| UAV-CAS (D9) | 플로우(디지털 트윈 + 실측 보정) | DoS, DDoS, blackhole, wormhole, replay, 스텔스, 협력 공격 | 플로우 특징 | 중간: 스웜·라우팅 중심 | 스텔스 클래스의 F1이 낮음 → 클래스별 보고 필요 |
| UAVCAN Dataset (D8) | CAN 버스 | flooding, fuzzing, replay | 버스 프레임 | 낮음: 기체 내부 버스 | 범위 밖 비교군으로만 사용 |

### 8.2 기존 연구가 보여 주는 공백 (D10, D9, D11)

- 실데이터가 드물고 시뮬레이션 충실도(무선, 지연 지터, 하드웨어 피드백)가 낮다.
- 공격 샘플 비율이 작아 정확도가 부풀려진다. 라벨이 스크립트 트리거에 의존한다.
- 다단계·협력·스텔스 공격이 거의 없다(스텔스 클래스 F1이 한 자릿수까지 떨어짐, D9).
- 교차 데이터셋 검증과 표준 벤치마크가 없고, 일반 IDS 데이터(NSL-KDD, CICIDS2017)는 UAV 프로토콜·텔레메트리를 담지 않는다(D10). D12는 다중 데이터셋 평가 사례다.
- 적대적 회피와 OOD 평가가 드물다(D11).

### 8.3 SITL/DVD 테스트베드 권장 데이터 수집 프로토콜

1. **시나리오 행렬**: (공격 클래스 × 공격 단계 × 비행 모드 × 미션 유형 × MTD on/off)를 요인 설계로 정의한다. 공격 클래스는 정찰(스캔, MAVLink 열거), 주입(명령·파라미터·waypoint 주입, M2, M7), 하이재킹(deauth→재연결, M6, D3), DoS/플러딩(M2, D14), replay, 텔레메트리·영상 유출(RTSP), GPS 스푸핑(D2)이다. ATT&CK 스타일의 단계 라벨을 함께 붙인다(H5).
2. **다중 관측점 동시 캡처**: (a) WLAN 모니터 모드 pcap(관리 프레임 포함: deauth/disassoc 수, RSSI), (b) 컴패니언 브리지·도커 네트워크 pcap, (c) mavlink-routerd 측 MAVLink tlog, (d) FC DataFlash/텔레메트리 상태(모드, EKF, GPS), (e) 컨테이너·웹 UI 로그. 관측점별로 분류기를 따로 학습하고 융합하면 D3의 사이버+물리 결합 결과와 비교할 수 있다.
3. **특징 설계**: MAVLink 메시지 ID n-gram·시퀀스(D5), 메시지 ID별 빈도, 시퀀스 번호 간격, sysid/compid 집합 변화, 서명 플래그(incompat_flags) 비율, COMMAND_LONG·PARAM_SET·MISSION_* 비율, 플로우 통계, 802.11 관리 프레임 통계, 물리 상태 잔차.
4. **라벨링**: 공격 오케스트레이터가 시작·종료 타임스탬프와 단계 ID를 자동으로 기록한다(D7 방식). 창(window) 단위 라벨에는 "공격 활성 비율" 임계를 명시한다. 스크립트 라벨의 오류를 줄이기 위해 일부 표본은 수동 검증한다(D10).
5. **정상 데이터 다양화**: 여러 미션(waypoint, loiter, RTL), GCS 조작 패턴, 배경 트래픽(웹 UI, RTSP 시청)을 넣는다. 센서 고장 등 **비악성 이상**도 넣어 오탐을 줄인다(D13).
6. **MTD 상호작용 분리**: MTD가 동작하면 트래픽 분포가 바뀐다(IP·포트·sysid 변경). 분류기 학습 데이터에 MTD on/off 두 조건을 모두 넣거나, MTD로 바뀌는 식별자 특징(IP, 포트, sysid 값 자체)을 제외해 **라벨 누설과 분포 이동**을 막는다.
7. **충실도 보강**: SITL로 대량 수집하고, 소량의 HITL 또는 실기체 데이터로 검증한다(D5는 SITL/HITL 양쪽, D2는 SITL/실비행). 무선 특성은 D9처럼 실측으로 보정하거나 지연·손실 주입을 쓴다.
8. **평가 프로토콜**: (a) 시나리오·세션 단위로 분할해 시간 누설을 막는다. (b) 교차 데이터셋 평가: DVD로 학습하고 D3/D4(Wi-Fi 공격), D6(MAVLink 주입), D2(DoS·GPS)의 겹치는 클래스에서 테스트한다. (c) 스텔스·저속 공격의 클래스별 F1을 보고한다(D9). (d) 적대적 회피와 OOD를 평가한다(D11). (e) 미지 클래스에는 one-class·novelty 보조 탐지기를 둔다(D1).
9. **디코이 연계 데이터 획득**: honey-drone·MAVLink 디코이(U5, U6, U7)가 받은 트래픽을 자동으로 "악성" 라벨 후보로 축적해 분류기를 주기적으로 재학습한다(R7, U4).
10. **공개**: 데이터 카드(시나리오 행렬, 관측점, 라벨 규칙, 클래스 분포, MTD 조건)와 수집 스크립트를 공개해 D10이 지적한 벤치마크 부재 문제에 대응한다.

---

## 9. BibTeX (확인한 필드만 기재)

```bibtex
@article{sengupta2020survey,
  author  = {Sengupta, Sailik and Chowdhary, Ankur and Sabur, Abdulhakim and Alshamrani, Adel and Huang, Dijiang and Kambhampati, Subbarao},
  title   = {A Survey of Moving Target Defenses for Network Security},
  journal = {IEEE Communications Surveys \& Tutorials},
  volume  = {22},
  number  = {3},
  pages   = {1909--1941},
  year    = {2020},
  doi     = {10.1109/COMST.2020.2982955}
}

@article{jalowski2022practical,
  author  = {Jalowski, {\L}ukasz and Zmuda, Marek and Rawski, Mariusz},
  title   = {A Survey on Moving Target Defense for Networks: A Practical View},
  journal = {Electronics},
  volume  = {11},
  number  = {18},
  pages   = {2886},
  year    = {2022},
  doi     = {10.3390/electronics11182886}
}

@article{sun2023survey,
  author  = {Sun, Rongbo and Zhu, Yuefei and Fei, Jinlong and Chen, Xingyu},
  title   = {A Survey on Moving Target Defense: Intelligently Affordable, Optimized and Self-Adaptive},
  journal = {Applied Sciences},
  volume  = {13},
  number  = {9},
  pages   = {5367},
  year    = {2023},
  doi     = {10.3390/app13095367}
}

@article{navas2021mtd,
  author  = {Navas, Renzo E. and Cuppens, Fr{\'e}d{\'e}ric and Boulahia Cuppens, Nora and Toutain, Laurent and Papadopoulos, Georgios Z.},
  title   = {{MTD}, Where Art Thou? {A} Systematic Review of Moving Target Defense Techniques for {IoT}},
  journal = {IEEE Internet of Things Journal},
  volume  = {8},
  number  = {10},
  pages   = {7818--7832},
  year    = {2021},
  doi     = {10.1109/JIOT.2020.3040358}
}

@article{zhang2025mtdai,
  author  = {Zhang, Tao and Kong, Fanyu and Deng, Dongshang and Tang, Xiangyun and Wu, Xuangou},
  title   = {Moving target defense meets artificial-intelligence-driven network: A comprehensive survey},
  journal = {IEEE Internet of Things Journal},
  volume  = {12},
  number  = {10},
  pages   = {13384--13397},
  year    = {2025},
  doi     = {10.1109/JIOT.2025.3533016}
}

@inproceedings{li2019timing,
  author    = {Li, Henger and Zheng, Zizhan},
  title     = {Optimal Timing of Moving Target Defense: A {Stackelberg} Game Model},
  booktitle = {IEEE Military Communications Conference (MILCOM)},
  year      = {2019},
  doi       = {10.1109/MILCOM47813.2019.9020963}
}

@inproceedings{li2020spatiotemporal,
  author    = {Li, Henger and Shen, Wen and Zheng, Zizhan},
  title     = {Spatial-Temporal Moving Target Defense: A {Markov} {Stackelberg} Game Model},
  booktitle = {Proc. International Conference on Autonomous Agents and Multiagent Systems (AAMAS)},
  year      = {2020},
  eprint    = {2002.10390},
  archivePrefix = {arXiv},
  url       = {https://arxiv.org/abs/2002.10390}
}

@inproceedings{eghtesad2020adversarial,
  author    = {Eghtesad, Taha and Vorobeychik, Yevgeniy and Laszka, Aron},
  title     = {Adversarial Deep Reinforcement Learning Based Adaptive Moving Target Defense},
  booktitle = {Decision and Game Theory for Security (GameSec 2020)},
  series    = {Lecture Notes in Computer Science},
  volume    = {12513},
  pages     = {58--79},
  publisher = {Springer},
  year      = {2020},
  doi       = {10.1007/978-3-030-64793-3_4}
}

@misc{sengupta2020bsmg,
  author        = {Sengupta, Sailik and Kambhampati, Subbarao},
  title         = {Multi-agent Reinforcement Learning in {Bayesian} {Stackelberg} {Markov} Games for Adaptive Moving Target Defense},
  year          = {2020},
  eprint        = {2007.10457},
  archivePrefix = {arXiv},
  doi           = {10.48550/arXiv.2007.10457}
}

@article{kim2022divergence,
  author  = {Kim, Sunghwan and Yoon, Seunghyun and Cho, Jin-Hee and Kim, Dong Seong and Moore, Terrence J. and Free-Nelson, Frederica and Lim, Hyuk},
  title   = {{DIVERGENCE}: Deep Reinforcement Learning-Based Adaptive Traffic Inspection and Moving Target Defense Countermeasure Framework},
  journal = {IEEE Transactions on Network and Service Management},
  volume  = {19},
  number  = {4},
  year    = {2022},
  doi     = {10.1109/TNSM.2021.3139928}
}

@article{huertas2024rl,
  author  = {Huertas Celdr{\'a}n, Alberto and S{\'a}nchez S{\'a}nchez, Pedro Miguel and von der Assen, Jan and Schenk, Timo and Bovet, G{\'e}r{\^o}me and Mart{\'i}nez P{\'e}rez, Gregorio and Stiller, Burkhard},
  title   = {{RL} and Fingerprinting to Select Moving Target Defense Mechanisms for Zero-Day Attacks in {IoT}},
  journal = {IEEE Transactions on Information Forensics and Security},
  volume  = {19},
  pages   = {5520--5529},
  year    = {2024},
  doi     = {10.1109/TIFS.2024.3402055}
}

@article{cao2024selfevolving,
  author  = {Cao, Yuan and Liu, Kun and Lin, Yeming and Wang, Luyao and Xia, Yuanqing},
  title   = {Deep-Reinforcement-Learning-Based Self-Evolving Moving Target Defense Approach Against Unknown Attacks},
  journal = {IEEE Internet of Things Journal},
  volume  = {11},
  number  = {20},
  pages   = {33027--33039},
  year    = {2024},
  doi     = {10.1109/JIOT.2024.3423022}
}

@misc{bose2024factored,
  author        = {Bose, Megha and Paruchuri, Praveen and Kumar, Akshat},
  title         = {A Factored {MDP} Approach To Moving Target Defense With Dynamic Threat Modeling and Cost Efficiency},
  year          = {2024},
  eprint        = {2408.08934},
  archivePrefix = {arXiv},
  doi           = {10.48550/arXiv.2408.08934}
}

@misc{liu2023pomdp,
  author        = {Liu, Ryan and Tahvildari, Ladan},
  title         = {Using {POMDP}-based Approach to Address Uncertainty-Aware Adaptation for Self-Protecting Software},
  year          = {2023},
  eprint        = {2308.02134},
  archivePrefix = {arXiv},
  doi           = {10.48550/arXiv.2308.02134}
}

@misc{haider2026roam,
  author        = {Haider, Mohammad Zakaria and Mali, Prabin and Nadeem, Muhammad and Paudyal, Sumit and Ding, Fei and Rahman, Mohammad Ashiqur},
  title         = {{ROAM}: Reinforcement Learning Optimized Adaptive Moving Target Defense for Smart Grid},
  year          = {2026},
  eprint        = {2610.12730},
  archivePrefix = {arXiv},
  doi           = {10.48550/arXiv.2610.12730}
}

@inproceedings{davanian2017diversity,
  author    = {Davanian, Ali and Massacci, Fabio and Allodi, Luca},
  title     = {Diversity: A Poor Man's Solution to Drone Takeover},
  booktitle = {Proc. 7th International Joint Conference on Pervasive and Embedded Computing and Communication Systems (PECCS)},
  pages     = {25--34},
  year      = {2017},
  doi       = {10.5220/0006408500250034}
}

@inproceedings{alismail2024mtd6g,
  author    = {Alismail, Ahmed and Whitworth, Huw and Al-Rubaye, Saba and Tsourdos, Antonios and James, Liz},
  title     = {Moving target defence in {6G} {UAV} networks},
  booktitle = {AIAA DATC/IEEE 43rd Digital Avionics Systems Conference (DASC)},
  year      = {2024},
  doi       = {10.1109/DASC62030.2024.10748746}
}

@misc{zhou2025uavswarmmtd,
  author        = {Zhou, Yuyang and Cheng, Guang and Du, Kang and Chen, Zihan and Qin, Tian and Zhao, Yuyu},
  title         = {From Static to Adaptive Defense: Federated Multi-Agent Deep Reinforcement Learning-Driven Moving Target Defense Against {DoS} Attacks in {UAV} Swarm Networks},
  year          = {2025},
  eprint        = {2506.07392},
  archivePrefix = {arXiv},
  doi           = {10.48550/arXiv.2506.07392},
  note          = {Accepted by IEEE TCCN (per arXiv comments)}
}

@article{wang2024honeypot,
  author  = {Wang, Yuntao and Su, Zhou and Benslimane, Abderrahim and Xu, Qichao and Dai, Minghui and Li, Ruidong},
  title   = {Collaborative Honeypot Defense in {UAV} Networks: A Learning-Based Game Approach},
  journal = {IEEE Transactions on Information Forensics and Security},
  volume  = {19},
  pages   = {1963--1978},
  year    = {2024},
  doi     = {10.1109/TIFS.2023.3318942}
}

@article{wan2024honeydrones,
  author  = {Wan, Zelin and Cho, Jin-Hee and Zhu, Mu and Anwar, Ahmed and Kamhoua, Charles and Singh, Munindar},
  title   = {Optimizing Effectiveness and Defense of Drone Surveillance Missions via Honey Drones},
  journal = {ACM Transactions on Internet Technology},
  year    = {2024},
  doi     = {10.1145/3701233}
}

@article{chen2026mavlinkhoneypot,
  author  = {Chen, Zigang and Cao, Zheng and Yu, Fulin and Yuan, Xiaochen and Zhu, Haihua},
  title   = {Mission-preserving protocol defense: An in-situ {MAVLink} honeypot with benchmark-calibrated thresholds and constant-space logging},
  journal = {Computer Communications},
  volume  = {257},
  pages   = {108613},
  year    = {2026},
  doi     = {10.1016/j.comcom.2026.108613}
}

@inproceedings{vasilomanolakis2018honeydrone,
  author    = {Vasilomanolakis, Emmanouil and Daubert, J{\"o}rg and Boopalan, Dhanasekar and M{\"u}hlh{\"a}user, Max},
  title     = {Don't Steal my Drone: Catching Attackers with an Unmanned Aerial Vehicle Honeypot},
  booktitle = {IEEE/IFIP Network Operations and Management Symposium (NOMS)},
  pages     = {1--2},
  year      = {2018},
  url       = {https://www.athene-center.de/en/research/publications/don-t-steal-my-drone-catching-attackers-with-an-un-1173}
}

@inproceedings{li2023swarmdiversity,
  author    = {Li, Ao and Chang, Sinyin and Li, Guorui and Chang, Yuanhaur and Fisher, Nathan and Chantem, Thidapat},
  title     = {Software and Behavior Diversification for Swarm Robotics Systems},
  booktitle = {Proc. 10th ACM Workshop on Moving Target Defense (MTD '23)},
  year      = {2023},
  doi       = {10.1145/3605760.3623765}
}

@article{griffioen2021cpsmtd,
  author  = {Griffioen, Paul and Weerakkody, Sean and Sinopoli, Bruno},
  title   = {A Moving Target Defense for Securing Cyber-Physical Systems},
  journal = {IEEE Transactions on Automatic Control},
  volume  = {66},
  number  = {5},
  pages   = {2016--2031},
  year    = {2021},
  doi     = {10.1109/TAC.2020.3005686}
}

@article{spyros2026iod,
  author  = {Spyros, Arnolnt and Chatzimisios, Periklis and Kavallieros, Dimitrios and Tsikrika, Theodora and Vrochidis, Stefanos and Kompatsiaris, Yiannis},
  title   = {A Comprehensive Survey and Taxonomy of Cybersecurity Challenges and Proactive Measures for {IoD}},
  journal = {ACM Computing Surveys},
  volume  = {58},
  number  = {7},
  year    = {2026},
  doi     = {10.1145/3785658}
}

@misc{amorim2025uavresilience,
  author        = {Amorim, Arthur and Taylor, Max and Kann, Trevor and Leavens, Gary T. and Harrison, William L. and Joneckis, Lance},
  title         = {{UAV} Resilience Against Stealthy Attacks},
  year          = {2025},
  eprint        = {2503.17298},
  archivePrefix = {arXiv},
  doi           = {10.48550/arXiv.2503.17298},
  note          = {To be featured in ICUAS'25 proceedings (per arXiv)}
}

@article{qi2024hopping,
  author  = {Qi, Jie and Zhang, Hongming and Qi, Xiaolei and Peng, Mugen},
  title   = {Deep Reinforcement Learning Based Hopping Strategy for Wideband Anti-Jamming Wireless Communications},
  journal = {IEEE Transactions on Vehicular Technology},
  volume  = {73},
  number  = {3},
  pages   = {3568--3579},
  year    = {2024},
  doi     = {10.1109/TVT.2023.3324387}
}

@inproceedings{azab2016escape,
  author    = {Azab, Mohamed and Mokhtar, Bassem and Abed, Amr S. and Eltoweissy, Mohamed},
  title     = {Toward Smart Moving Target Defense for {Linux} Container Resiliency},
  booktitle = {Proc. IEEE 41st Conference on Local Computer Networks (LCN)},
  pages     = {619--622},
  year      = {2016},
  eprint    = {1611.03065},
  archivePrefix = {arXiv},
  url       = {https://arxiv.org/abs/1611.03065}
}

@article{li2023oadsf,
  author  = {Li, Yuanbo and Hu, Hongchao and Liu, Wenyan and Yang, Xiaohan},
  title   = {An Optimal Active Defensive Security Framework for the Container-Based Cloud with Deep Reinforcement Learning},
  journal = {Electronics},
  volume  = {12},
  number  = {7},
  pages   = {1598},
  year    = {2023},
  doi     = {10.3390/electronics12071598}
}

@article{zhou2025scaleshield,
  author  = {Zhou, Yuyang and Cheng, Guang and Du, Kang},
  title   = {Enhancing Microservice Security Through Adaptive Moving Target Defense Policies to Mitigate {DDoS} Attacks in Cloud-Native Environments},
  journal = {Future Internet},
  volume  = {17},
  number  = {12},
  pages   = {580},
  year    = {2025},
  doi     = {10.3390/fi17120580}
}

@article{ge2022iotmtddeception,
  author  = {Ge, Mengmeng and Cho, Jin-Hee and Kim, Dongseong and Dixit, Gaurav and Chen, Ing-Ray},
  title   = {Proactive Defense for Internet-of-Things: Moving Target Defense With Cyberdeception},
  journal = {ACM Transactions on Internet Technology},
  year    = {2022},
  eprint  = {2005.04220},
  archivePrefix = {arXiv},
  url     = {https://arxiv.org/abs/2005.04220},
  note    = {Final ACM DOI not verified}
}

@article{zambianco2024decoy,
  author  = {Zambianco, Marco and Facchinetti, Claudio and Siracusa, Domenico},
  title   = {A Proactive Decoy Selection Scheme for Cyber Deception using {MITRE} {ATT\&CK}},
  journal = {Computers \& Security},
  year    = {2024},
  doi     = {10.1016/j.cose.2024.104144}
}

@misc{farhad2026mtdplayground,
  author        = {Farhad, Mohammad and Tahera, Mohoshin Ara and Thapa, Padam Jung and Dass, Shuvalaxmi and Acharya, Bhupendra},
  title         = {{MTD-Playground}: An Attacker-Aware Evaluation of {SDN}-Enabled Network Path Randomization},
  year          = {2026},
  eprint        = {2607.12199},
  archivePrefix = {arXiv},
  doi           = {10.48550/arXiv.2607.12199}
}

@inproceedings{deng2022sros2,
  author    = {Deng, Gelei and Xu, Guowen and Zhou, Yuan and Zhang, Tianwei and Liu, Yang},
  title     = {On the (In)Security of Secure {ROS2}},
  booktitle = {Proc. ACM SIGSAC Conference on Computer and Communications Security (CCS)},
  year      = {2022},
  doi       = {10.1145/3548606.3560681}
}

@inproceedings{mayoral2022sros2,
  author    = {Mayoral-Vilches, V{\'i}ctor and White, Ruffin and Caiazza, Gianluca and Arguedas, Mikael},
  title     = {{SROS2}: Usable Cyber Security Tools for {ROS} 2},
  booktitle = {IEEE/RSJ International Conference on Intelligent Robots and Systems (IROS)},
  pages     = {11253--11259},
  year      = {2022},
  doi       = {10.1109/IROS47612.2022.9982129}
}

@article{koubaa2019mavlink,
  author  = {Koubaa, Anis and Allouch, Azza and Alajlan, Maram and Javed, Yasir and Belghith, Abdelfettah and Khalgui, Mohamed},
  title   = {Micro Air Vehicle Link ({MAVLink}) in a Nutshell: A Survey},
  journal = {IEEE Access},
  volume  = {7},
  pages   = {87658--87680},
  year    = {2019},
  doi     = {10.1109/ACCESS.2019.2924410}
}

@article{kwon2018mavlink,
  author  = {Kwon, Young-Min and Yu, Jaemin and Cho, Byeong-Moon and Eun, Yongsoon and Park, Kyung-Joon},
  title   = {Empirical Analysis of {MAVLink} Protocol Vulnerability for Attacking Unmanned Aerial Vehicles},
  journal = {IEEE Access},
  volume  = {6},
  pages   = {43203--43212},
  year    = {2018},
  doi     = {10.1109/ACCESS.2018.2863237}
}

@inproceedings{allouch2019mavsec,
  author    = {Allouch, Azza and Cheikhrouhou, Omar and Koub{\^a}a, Anis and Khalgui, Mohamed and Abbes, Tarek},
  title     = {{MAVSec}: Securing the {MAVLink} Protocol for {Ardupilot/PX4} Unmanned Aerial Systems},
  booktitle = {15th International Wireless Communications \& Mobile Computing Conference (IWCMC)},
  pages     = {621--628},
  year      = {2019},
  doi       = {10.1109/IWCMC.2019.8766667}
}

@inproceedings{du2024mavlinkhijack,
  author    = {Du, Fei and Ge, Jinai and Wang, Wen and Zou, Yuwen and Chang, Sang Yoon and Fan, Wenjun},
  title     = {Exploiting the Vulnerabilities in {MAVLink} Protocol for {UAV} Hijacking},
  booktitle = {17th International Conference on Security of Information and Networks (SIN)},
  year      = {2024},
  doi       = {10.1109/SIN63213.2024.10871546}
}

@misc{dixit2025mavshield,
  author        = {Dixit, Bhavya and A., Ananthapadmanabhan and Thahsin, Adheeba and Pathak, Saketh and Kasbekar, Gaurav S. and Maity, Arnab},
  title         = {A Novel Cipher for Enhancing {MAVLink} Security: Design, Security Analysis, and Performance Evaluation Using a Drone Testbed},
  year          = {2025},
  eprint        = {2504.20626},
  archivePrefix = {arXiv},
  url           = {https://arxiv.org/abs/2504.20626}
}

@inproceedings{krasnyanszki2024deauth,
  author    = {Krasny{\'a}nszki, Br{\'u}n{\'o} and Brassai, S{\'a}ndor Tiham{\'e}r and N{\'e}meth, Andr{\'a}s},
  title     = {{UAV} weaknesses against deauthentication based hijacking attacks},
  booktitle = {IEEE 22nd World Symposium on Applied Machine Intelligence and Informatics (SAMI)},
  pages     = {493--498},
  year      = {2024},
  doi       = {10.1109/SAMI60510.2024.10432859}
}

@misc{konapalli2025ardupilot,
  author        = {Konapalli, Yasaswini and Ben Othmane, Lotfi and Tunc, Cihan and Benchellal, Feras and Mudagere, Likhita},
  title         = {Reverse Engineering and Control-Aware Security Analysis of the {ArduPilot} {UAV} Framework},
  year          = {2025},
  eprint        = {2512.01164},
  archivePrefix = {arXiv},
  doi           = {10.48550/arXiv.2512.01164}
}

@misc{px4signing,
  author       = {{PX4 Development Team}},
  title        = {{MAVLink} Message Signing},
  howpublished = {PX4 User Guide},
  url          = {https://docs.px4.io/main/en/mavlink/message_signing.html},
  note         = {Accessed 2026-12-15}
}

@misc{ardupilotsecurity,
  author       = {{ArduPilot Dev Team}},
  title        = {Security},
  howpublished = {ArduPilot Developer Documentation},
  url          = {https://ardupilot.org/dev/docs/security-landing-page.html},
  note         = {Accessed 2026-12-15}
}

@inproceedings{whelan2020novelty,
  author    = {Whelan, Jason and Sangarapillai, Thanigajan and Minawi, Omar and Almehmadi, Abdulaziz and El-Khatib, Khalil},
  title     = {Novelty-based Intrusion Detection of Sensor Attacks on Unmanned Aerial Vehicles},
  booktitle = {Proc. 16th ACM Symposium on QoS and Security for Wireless and Mobile Networks (Q2SWinet)},
  pages     = {23--28},
  year      = {2020},
  doi       = {10.1145/3416013.3426446}
}

@misc{whelan2020uavattackdataset,
  author       = {Whelan, Jason and others},
  title        = {{UAV} Attack Dataset},
  howpublished = {IEEE DataPort},
  year         = {2020},
  doi          = {10.21227/00dg-0d12}
}

@article{hassler2024cpids,
  author  = {Hassler, Samuel Chase and Mughal, Umair Ahmad and Ismail, Muhammad},
  title   = {Cyber-Physical Intrusion Detection System for Unmanned Aerial Vehicles},
  journal = {IEEE Transactions on Intelligent Transportation Systems},
  volume  = {25},
  number  = {6},
  pages   = {6106--6117},
  year    = {2024},
  url     = {https://ieeexplore.ieee.org/document/10368002}
}

@misc{hassler2023dataset,
  author       = {Hassler, Samuel and Mughal, Umair and Ismail, Muhammad},
  title        = {Cyber-Physical Dataset for {UAVs} Under Normal Operations and Cyber-Attacks},
  howpublished = {IEEE DataPort},
  year         = {2023},
  doi          = {10.21227/6f22-py65}
}

@inproceedings{jeong2021muvids,
  author    = {Jeong, Seonghoon and Park, Eunji and Seo, Kang Uk and Yoo, Jeong Do and Kim, Huy Kang},
  title     = {{MUVIDS}: False {MAVLink} Injection Attack Detection in Communication for Unmanned Vehicles},
  booktitle = {Workshop on Automotive and Autonomous Vehicle Security (AutoSec), co-located with NDSS},
  year      = {2021},
  doi       = {10.14722/autosec.2021.23036}
}

@misc{hcrl_mavlink_dataset,
  author       = {{Hacking and Countermeasure Research Lab (HCRL), Korea University}},
  title        = {{MAVLink} Message ID Sequence Dataset},
  howpublished = {Dataset web page},
  url          = {https://sites.google.com/hksecurity.net/hcrl/Datasets/mavlink-message-id-sequence-dataset}
}

@inproceedings{park2020unsupervised,
  author    = {Park, Kyung Ho and Park, Eunji and Kim, Huy Kang},
  title     = {Unsupervised Intrusion Detection System for Unmanned Aerial Vehicle with Less Labeling Effort},
  booktitle = {Information Security Applications (WISA 2020)},
  series    = {Lecture Notes in Computer Science},
  volume    = {12583},
  publisher = {Springer},
  year      = {2020},
  doi       = {10.1007/978-3-030-65299-9_4}
}

@misc{kim2022uavcan,
  author        = {Kim, Dongsung and Song, Yuchan and Kwon, Soonhyeon and Kim, Haerin and Yoo, Jeong Do and Kim, Huy Kang},
  title         = {{UAVCAN} Dataset Description},
  year          = {2022},
  eprint        = {2212.09268},
  archivePrefix = {arXiv},
  doi           = {10.48550/arXiv.2212.09268}
}

@misc{mishra2026uavcas,
  author        = {Mishra, Sripath and Bhargava, Bharat and Liu, Zizheng and Islam, Shafkat},
  title         = {{UAV-CAS}: A Calibrated Digital-Twin Dataset for Intrusion Detection in {UAV} Swarm Networks},
  year          = {2026},
  eprint        = {2606.17845},
  archivePrefix = {arXiv},
  doi           = {10.48550/arXiv.2606.17845}
}

@article{islam2025uavids,
  author  = {Islam, MD Sakibul and Mahmoud, Ashraf Sharif and Sheltami, Tarek Rahil},
  title   = {{AI}-Enhanced Intrusion Detection for {UAV} Systems: A Taxonomy and Comparative Review},
  journal = {Drones},
  volume  = {9},
  number  = {10},
  pages   = {682},
  year    = {2025},
  doi     = {10.3390/drones9100682}
}

@inproceedings{panda2025gan,
  author    = {Panda, Deepak Kumar and Guo, Weisi},
  title     = {Generative Adversarial Evasion and Out-of-Distribution Detection for {UAV} Cyber-Attacks},
  booktitle = {IEEE International Conference on Systems, Man, and Cybernetics (SMC)},
  year      = {2025},
  doi       = {10.1109/SMC58881.2025.11343517}
}

@article{attaullah2026robolstm,
  author  = {Attaullah, Hafiz Muhammad and Khan, Inam Ullah and Alam, Muhammad Mansoor and Su'ud, Mazliham Mohd and Kaushik, Keshav},
  title   = {{RoboLSTM-IDS}: multi-dataset evaluation of deep learning framework for {UAV} network},
  journal = {PeerJ Computer Science},
  volume  = {12},
  pages   = {e3500},
  year    = {2026},
  doi     = {10.7717/peerj-cs.3500}
}

@inproceedings{rahimi2025scart,
  author    = {Rahimi, Eliron and Girstein, Kfir and Malits, Roman and Mendelson, Avi},
  title     = {{SCART}: Simulation of Cyber Attacks for Real-Time},
  booktitle = {Proc. 15th International Conference on Simulation and Modeling Methodologies, Technologies and Applications (SIMULTECH)},
  pages     = {27--38},
  publisher = {SciTePress},
  year      = {2025},
  doi       = {10.5220/0013505200003970}
}

@misc{sharma2024attentionuav,
  author        = {Sharma, Ashish and Vaddhiparthy, SVSLN Surya Suhas and Goparaju, Sai Usha and Gangadharan, Deepak and Kandath, Harikumar},
  title         = {Attention Meets {UAVs}: A Comprehensive Evaluation of {DDoS} Detection in Low-Cost {UAVs}},
  year          = {2024},
  eprint        = {2406.19881},
  archivePrefix = {arXiv},
  doi           = {10.48550/arXiv.2406.19881}
}

@misc{tufekci2026dude,
  author        = {Tufekci, Burak and Tunc, Cihan},
  title         = {Context-Aware Operational Security for Autonomous Drones},
  year          = {2026},
  eprint        = {2609.19021},
  archivePrefix = {arXiv},
  doi           = {10.48550/arXiv.2609.19021}
}

@misc{dvd_github,
  author       = {Aleks, Nicholas},
  title        = {Damn Vulnerable Drone},
  howpublished = {GitHub repository},
  url          = {https://github.com/nicholasaleks/Damn-Vulnerable-Drone},
  note         = {Accessed 2026-12-15}
}
```

> BibTeX 주의:
> - `dvd_github`의 저자명은 GitHub 계정명(nicholasaleks)에서 추정했다. 투고 전에 저장소 README에서 확인해야 한다.
> - `whelan2020uavattackdataset`의 공동 저자는 DataPort 페이지에서 확인하지 못해 "others"로 두었다.
> - `ge2022iotmtddeception`의 ACM DOI는 확인하지 못했다.
> - `hassler2024cpids`의 저널 DOI는 확인하지 못해 IEEE Xplore URL을 넣었다.
