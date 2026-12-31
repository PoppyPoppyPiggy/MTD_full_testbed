# 스택 4 고장: 남은 MTD 규칙 때문에 Wi-Fi 공격자가 결합하지 못함 (2026-12-27)

상태: 고침, 재발 방지 들어감. 실험 항목이 아니라 사건 기록이다. 관련 실험: 2026-12-26_s37c_high.md.

## 증상
- 2026-12-27 20:26–20:50, §37c V_high 스택 4에서 블록 9, 14, 19의 모든 시도(팔 3 × 2회 × 3블록 = 18번)가 "wifi attacker could not join"으로 실패 (runs/s37c/high/stack_4.log; 지금은 _superseded_interrupted_20261227T205312_s4/logs).
- run meta.json(예: 20261227T202617_s4_SC1_mission_hijack_flight_constant_member_f0.5_r0): prepare hb false, join associated true, ping_replies 0.

## 원인
- 수리 에이전트가 nsenter iptables-save로 확인(조정자 보고): 스택 4 CC netns에 남은 MTD 규칙. TM_MAV_PORT_HOP의 tcp/5760 REJECT(165회 적중), TM_WEB_PORT_HOP의 3000, nat 재지정 30921→5760, 28444→3000.
- 이 규칙은 2026-12-26 20:59에 세션 종료로 죽은 V_high run이 남겼다.
- closed_loop_rate.run은 prepare()(:207)와 wifi_attacker.join()(:216)을 MultiMTD.revert_all()(:233)보다 먼저 부른다(mtd/closed_loop_rate.py, 이 노트에서 줄 번호 확인). 그래서 뒤의 run마다 정리 전에 hb/join 점검에서 실패했다.

## 고침
- 2026-12-27 ~20:55 스택 4의 TM_* 사슬을 비움. 스크립트와 스냅숏: C:\Users\user\AppData\Local\Temp\claude\s\596428191043\scratchpad\s4fix_repair.sh, s4_iptables_before.txt, s4_iptables_after.txt (20:52, 임시 폴더라 지워질 수 있음; 오래 둘 사본은 기록 없음).
- 확인: hb True, join ping 1 (조정자 보고).
- 재발 방지: infra_stacks/mtd_guard.sh가 queue/s37c_stack.sh와 queue/s41_stack.sh의 매 run 전에 스택 CC netns의 남은 TM_* 규칙을 비움. tests/test_mtd_guard.py 3 passed. 커밋 4aa9c93 (2026-12-27 20:55:52).

## 옮긴 것과 다시 돌리는 것
- 실패한 18번 시도와 블록 24의 부분 run: runs/s37c/high/_superseded_interrupted_20261227T205312_s4 (runs 19개, logs, runs_s4.jsonl.dropped).
- dropped 표시 b9, b14, b19: runs/s37c/high/_superseded_s4fault_20261227로 옮김 → 큐가 이 블록을 다시 돌린다.
- 등록 규칙과의 관계는 2026-12-26_s37c_high.md "계획과 달라진 점"을 볼 것(EVAL_CRITERIA에 이탈로 적어야 함).

## 오염 점검: 남은 규칙이 세어진 run을 조용히 바꿨을 수 있나? → 아니다
1. 2026-12-26 20:59와 2026-12-27 20:25 사이에는 어느 스택에서도 run이 없었다(러너 없음).
2. V_rand는 2026-12-26 20:12에, V_high 블록 0–4는 20:47에 끝났다. 둘 다 run이 죽기(20:59) 전이다.
3. 모든 run에서 MultiMTD.revert_all()(mtd_internal/multi_mtd.py:465–490: 모든 CHAINS, QUAR_OUT, 키 경로, 디코이, 별칭 IP를 비움)이 closed_loop_rate.py:233에서 캡처와 측정 창 시작(t0, :240)보다 먼저 돈다. 남은 규칙은 prepare()/join()에만 닿을 수 있고, 그러면 run이 무효로 실패한다. 조용히 바뀌지 않는다.
4. §40은 시뮬레이터만 쓴다.
- 결론: 무효가 되는 결과는 없다. V_rand는 다시 계산하지 않는다.
- 이 노트에서 직접 확인한 것: (2)의 시각(stack 로그, done_b 표시), closed_loop_rate.py:207–240의 호출 순서. (1), (3)의 multi_mtd.py 내용, iptables 내용, 수리 결과는 조정자 보고를 옮긴 것이다.
- 남는 점: 이 노트가 읽은 closed_loop_rate.py는 wt_flow39 사본이다. 스택 스크립트는 TIFS_PR4=/home/user/tifs/wt_d35/.../mtd를 쓰므로 실제로 불리는 사본이 같은지는 확인하지 않았다.
