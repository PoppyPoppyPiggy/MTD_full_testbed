# 데이터 보존 규칙 (2026-12-23)

이 프로젝트(TIFS)의 데이터에만 적용한다. 대상은 `~/tifs` 아래이고, 메인 체크아웃(`~/tifs/MTD_full_testbed`), 가상 환경,
다른 프로젝트의 폴더는 건드리지 않는다. 실행 도구는 `tools/data_retention.py`다(기본은 목록만, `--apply`일 때 지운다).

## 남기는 것

- 원시 측정: run 폴더의 `meta.json`, `mtd_actions.jsonl`, 압축한 pcap(`*.pcap.zst`)과 sha256 목록
  (`results/pcap_zstd/originals.sha256`, `compressed.sha256`).
- 결과 JSON/CSV, 그림, 보고서(HTML, md).
- 선택·배치한 체크포인트와, 선택되지 않은 seed의 체크포인트까지 모두. 이유: `tools/attacker_compare.py`와 seed 단위 재생이 모든
  seed를 다시 읽는다. PPO 학습이 같은 seed에서 비트 단위로 같은 정책을 다시 만드는지는 확인하지 않았으므로, "다시 만들 수 있다"고
  보지 않는다. 지금 크기는 1,191개, 0.81 GB이고, 도구가 매번 목록에 크기를 적는다.
- 설정과 출처 기록(provenance).
- `_superseded*` 폴더 전체(제외한 run의 증거). 그 안의 pcap도 압축만 하고 지우지 않는다.
- 서로 다른 run 기록 안의 같은 파일 사본(1 MB 넘는 것 281개, 0.48 GB). 하드 링크로 합치면 나중에 한쪽을 제자리에서 다시 쓸 때
  다른 쪽도 바뀌므로 합치지 않고 크기만 적는다.

## 실험이 끝나고 분석을 쓴 뒤 지우는 것

1. 압축본이 검증된 원본 pcap: `X.pcap.zst`의 압축을 푼 내용이 `originals.sha256`의 `X.pcap` 해시와 같을 때만 `X.pcap`을 지운다.
   그 전에 `tools/pcap_zstd.sh`가 끝난 run의 pcap을 압축한다(10분 넘게 바뀌지 않았고 쓰고 있는 tcpdump가 없는 것만).
2. smoke 실행의 `data/`, `results/`: 같은 파이프라인의 전체 실행이 보고서를 만든 뒤에만 지운다. smoke의 `report.html`, 로그,
   단계 기록, 상태 파일은 남긴다.
3. `~/tifs/scratch_*` 폴더.
4. 재생성 가능한 특징 캐시와 중간 텐서, 중복 로그는 해당하는 것이 생기면 이 목록에 경로 규칙을 더한다. 지금 CTI 평가의 `raw/*.pkl`은
   보고된 지표를 다시 계산하는 시험 로짓이므로 결과로 본다.

## 지우기 전 확인

- 후보의 경로(절대 경로, `~/tifs` 기준, run 폴더 기준)가 보고서나 증거 파일에 나오면 지우지 않는다. 대상은 `docs/`, `results/`와
  run 폴더의 json, md, html, csv, tsv, txt, jsonl, 그리고 바탕화면 `tifs_view`의 페이지다. 목록 파일(pcap 해시 목록, 디스크 목록,
  이 도구의 기록)은 참조로 세지 않는다. smoke 실행의 경우 그 smoke 실행 자신의 보고서는 참조로 세지 않는다.
- 지운 파일마다 경로, 바이트, sha256, 이유를 `~/tifs/results/retention/retention_<시각>.tsv`에 남기고, 합계는 같은 이름의 `.json`에 남긴다.

## 언제 도는가

- 폐루프 러너(`pipeline/e2e/steps/s12_closed_loop_a2_shard.sh`): 마지막으로 끝나는 러너가 압축과 정리를 한 번 돌린다.
- 전체 파이프라인(`pipeline/00_run_all.sh`): 보고서 단계 다음의 마지막 단계(`retention`).
- 손으로: `$TPY tools/data_retention.py` (목록), `--apply` (적용), `--compress RUN_ROOT` (압축 먼저).
