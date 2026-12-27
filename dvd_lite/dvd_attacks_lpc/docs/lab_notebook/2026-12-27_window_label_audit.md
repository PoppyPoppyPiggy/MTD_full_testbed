# 창 라벨 감사: 스택 불일치로 모든 창이 benign이 되는 오류 (2026-12-27)

상태: 감사 끝남. 읽기 전용(이 노트만 새로 씀). 실험 항목이 아니라 점검 기록이다. 커밋하지 않음, 테스트베드·도커·학습 건드리지 않음.

## 오류 (오늘 찾음)
- `cti/build_windows.py:32-34` `window_rows`는 유선 공격자 라벨을 `tifs.config.ATTACKER_IP`로 정한다. 이 값은 import 때 env `TIFS_STACK`으로 고정된다(`tifs/config.py:31-36`, `10.<13+k>.0.240`).
- 스택 k에서 기록한 run을 TIFS_STACK≠k인 프로세스에서 창으로 만들면 오류 없이 모든 창이 benign이 된다(`label = tech if act and attacker_pkts[w] > 0`, `build_windows.py:68`).
- `mtd_internal/measure_levels.py:471-500` `cmd_windows`는 모든 스택의 rows_stack*.jsonl을 한 프로세스에서 처리하므로 이 오류를 가진다. `tools/ed_windows.py`(E-D)는 스택 가드를 넣어 불일치 시 멈춘다.
- Wi-Fi 쪽 라벨은 meta의 `wifi_attacker.ip` 또는 `wifi_attacker_ip`(`build_windows.py:33`)로 정한다. 192.168.13.200은 모든 스택에서 같다(`WIFI_SUBNET` 192.168.13.0/24는 스택 netns 안, `config.py:37`). 그래서 Wi-Fi 라벨은 스택과 무관하다. 단, meta에 이 키가 없으면 Wi-Fi 공격자 창도 모두 benign이 된다(아래 s30 draft).
- 라벨만 바뀐다. `attacker_pkts`는 라벨 전용이고 특징이 아니다(`tifs/features.py:45-53,73-74`). 그래서 CTI 예측 열(pt_/ps_/pn_)은 이 오류와 무관하다.

## 방법
- 스크립트: `C:\Users\user\AppData\Local\Temp\claude\s\596428191043\scratchpad\wl_b.py`(표별 run 단위 집계), `wl_g.py`(pred_s31), `wl_m.py`(s30 draft, E-D main 칸), 나머지 `wl_*.sh`는 탐색. `nice -n 10`, 프로세스 1개, user 권한.
- 표마다: run별로 label ≠ benign 창 수를 세고, `attack ≠ benign`인 run 중 0인 run을 센다. 스택은 run id의 `_s<K>_`, 또는 원천 meta.json의 `stack`/`attacker_ip`로 확인.
- 다른 창 생성 경로도 찾았다: `window_rows` 호출(`build_pred_s30.py:61`, `measure_levels.py:492`, `ed_windows.py:47`), 파이프라인(`pipeline/e2e/steps/s05_cti.sh:9`, `infra_wsl/flows40_pipeline.sh:47`), `Featurizer(t0)` 기본 라벨을 쓰는 곳(`closed_loop.py:212`, `closed_loop_rate.py:242`, `measure_recon_variants.py:166`, `measure_recon_versions.py:68`, `tools/cti_path_eval.py:42`). attacker_pkts를 결과에 쓰는 곳은 `measure_recon_versions.py:82-87`뿐이다.
- 핵심 날짜: TIFS_STACK 주소 지정은 커밋 3a7a39d(2026-12-18 17:04)에서 처음 들어왔다(`git log -S TIFS_STACK -- tifs/config.py`). 그 전의 모든 run은 스택 0(10.13.0.240)이다.

## 표별 결과

| 표 | 창 / run | 공격 run | 공격 창 0인 공격 run | 기록 스택 | 쓰인 곳 | 판정 |
|---|---|---|---|---|---|---|
| /home/user/tifs/data/cti_windows_flows40.csv (md5 88fff4d8…, 2026-12-16 02:12) | 28,038 / 198 | 188 | 0 | 0 (원천 meta 198개 모두 attacker_ip 10.13.0.240, stack 키 없음; 3a7a39d 이전) | results/cti_live 학습(provenance args.windows), flow40_eval_v2 연구 표, AUC/정확도 0.336 등 | OK |
| /home/user/tifs/data/cti_windows_flows40_pooled.csv = /home/user/tifs/e2e/e2e_20261217/data/cti_windows_flows40_pooled.csv (md5 50fcdd1d… 같음) | 28,038 / 198 | 188 | 0 | 0 | **배포 CTI cti_live_pooled 학습**(`tcn_hier_provenance.json` args.windows, 2026-12-17 18:54), ppo_pred_hier_pooled.csv(OOF) | OK |
| /home/user/tifs/data/cti_windows_all.csv (2026-12-15) | 8,906 / 78 | 68 | 0 | 0 | 이전 CTI(대체됨) | OK |
| /home/user/tifs/runs/s31/main/pred_s31.csv (= runs/s31/fix1/pred_s31.csv 심볼릭 링크; §31, §40, §42 입력) | 28,738 / 177 | outsider 148, member 29 | 0 / 0 (member 공격 창 최소 32, 중앙 62) | outsider: 스택 0 (OOF). member: 스택 1–4 (s1 8, s2 8, s3 6, s4 7), meta wifi ip 192.168.13.200 | §31/§40/§42 시뮬레이터 PRED | OK |
| /home/user/tifs/runs/s31/main/_superseded_label_20261225/pred_s31.csv | – | outsider 148, member 29 | outsider 0, **member 29/29** | 스택 1–4 | 대체됨(2026-12-25에 이미 다시 만듦) | 이미 고친 옛 오류 |
| /home/user/tifs/results/s30_pred/ppo_pred_s30_draft.csv (2026-12-25 12:44) | 27,180 / 182 | outsider 148, member 34 | outsider 0, **member 34/34** | s30_mb/s30_g1: 스택 1, 4 (meta에 wifi_attacker 키 없음), s16: 합성 meta(wifi ip 없음, 공격자 192.168.13.15) | 초안(파이프라인 점검). provenance 밖에서 이 파일을 가리키는 것 없음(grep runs/ results/ queue/ docs/) | 영향 있음, 그러나 쓰이지 않음 |
| /home/user/tifs/results/eb25_smoke_s1/windows_cti.csv | 181 / 2 | 2 | 0 | 1 (TIFS_STACK=1로 만듦, ed_windows.py 주석) | §29 E-D 동등성 기준 | OK |
| /home/user/tifs/runs/ed/_superseded_smoke_stack0label_20261227/windows_cti_partial.csv | 124 / 1 | 1 | **1/1** | 2 | 오늘 오류를 찾은 스모크, 대체됨 | 오류 사례(이미 격리) |
| /home/user/tifs/runs/ed/_superseded_smoke_pre_wrapper_20261227/windows_cti_partial.csv | 124 / 1 | 1 | 0 | 2 | 대체됨 | OK |
| /home/user/tifs/runs/ed/smoke/windows_cti_partial.csv | 124 / 1 | 1 | 0 | 2 | E-D 스모크 | OK |
| /home/user/tifs/runs/ed/smoke/retrain/fold1/windows_train.csv | 28,162 / 199 | 189 | 0 | 0 + E-D 칸 | E-D 재학습 스모크 | OK |
| /home/user/tifs/runs/ed/main/cells/*.csv (진행 중, 이 시점 158개) | – | 158 | 0 | 여러 스택(ed_windows 스택 가드) | §29 E-D 본 실행 | OK (지금까지) |
| /home/user/tifs/results/cti_path_shift/wifi_windows.csv (2026-12-16) | 537 / 4 | – | label 열 없음(label_time만) | 0 | Wi-Fi 경로 이동 점검 | 해당 없음 |

## 라벨을 쓰지 않는 결과 (확인만)
- §16 recon_variants `b_cti_detection.json`: 탐지율은 시간 구간(t_recon_start–t_recon_end)과 CTI argmax로 계산한다(`measure_recon_variants.py:186-204`). attacker_pkts를 쓰지 않는다 → 영향 없음.
- recon_versions(`results/recon_versions*/`, 2026-12-17): attacker_pkts를 쓰지만 스택 도입(12-18) 전, 스택 0 → 영향 없음.
- 폐루프(closed_loop.py, closed_loop_rate.py): Featurizer는 특징만 쓰고, 각 스택 러너가 자기 TIFS_STACK으로 돈다(`s12_closed_loop_a2_shard.sh:12`) → 영향 없음.
- compare_oof_vs_deployed.json: 예측끼리 비교(라벨 없음).
- G2(passive 멤버 AUC 0.5, EVAL_CRITERIA.md:1007,1120): run의 공격자 유형으로 가르고 창 라벨은 쓰지 않는다(라벨 쓰는 코드 확인 안 함; 추정).
- §25 eb25 전체 windows_cti.csv는 디스크에 없다(만들어진 적 없음). §29 데이터는 ed_windows.py가 만들고 있다.

## 판정
- **배포 CTI(cti_live_pooled, §41이 --cti-dir로 씀): 영향 없음.** 학습 표의 198 run 모두 스택 0에서 기록됐고(스택 기능 이전), 188개 공격 run 전부 공격 창이 있다. 또한 라벨 오류는 예측 열을 바꾸지 못한다.
- results/cti_live: 같은 이유로 영향 없음.
- §31/§40/§42 PRED(pred_s31.csv): 영향 없음. 스택 1–4 멤버 run도 Wi-Fi ip(스택 무관)로 라벨되고 29개 모두 공격 창이 있다.
- AUC/정확도(flow40_eval_v2, 0.336, 0.919): 스택 0 표에서 나옴 → 영향 없음.
- 오류가 실제로 난 표 3개는 모두 이미 대체됐거나 쓰이지 않았다: E-D 스모크(stack0label, 오늘 격리), pred_s31 옛 판(_superseded_label_20261225), s30 초안.

## 다시 계산해야 할 것
- 없음(지금 쓰이는 표 기준).
- 주의 1: `measure_levels.py windows`(cmd_windows)는 고치지 않은 채로 남아 있다. 여러 스택 칸을 이 명령으로 창으로 만들면 다시 같은 오류가 난다. 쓰려면 ed_windows.py처럼 스택별 프로세스로 돌리거나 run meta의 스택으로 ATTACKER_IP를 정해야 한다.
- 주의 2: s30_mb/s30_g1 멤버 칸의 meta에는 wifi_attacker 키가 없다. 이 칸을 다시 창으로 만들면 공격 창이 0이 된다(스택과 별개의 원인).
- 주의 3: E-D main은 진행 중이다. 이 노트는 158개 칸 표까지만 확인했다.
