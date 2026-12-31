"""
Fixed attack scenarios on the DVD testbed.  The attacker executes a scenario exactly as written (no adaptive
attacker model); each scenario ends in one final objective.  Scenarios share their first steps, so a run looks
the same as several other scenarios until a branch point - telling which scenario is under way, and what
comes next, is the CTI classifier's job.

Techniques follow the Damn Vulnerable Drone wiki attack pages; stages follow MITRE ATT&CK tactic order.

  branch points
    after recon_scan            : mavlink_fingerprint (SC1 SC2 SC3 SC5 SC7) | param_extract (SC4) | cc_bruteforce (SC6)
    after mavlink_fingerprint   : mission_extract (SC1) | mode_inject (SC2) | param_extract (SC3 SC7) | link_flood (SC5)
    after ... > param_extract   : flight_termination (SC3) | mission_extract (SC7)
"""
SCENARIOS = {
    "SC1_mission_hijack": {"objective": "비행 경로 탈취 (임무 웨이포인트 교체)",
                           "steps": ["recon_scan", "mavlink_fingerprint", "mission_extract", "waypoint_inject"]},
    "SC2_mode_hijack": {"objective": "비행 모드 강제 변경 (LAND/RTL)",
                        "steps": ["recon_scan", "mavlink_fingerprint", "mode_inject"]},
    "SC3_crash": {"objective": "비행 종료 명령으로 추락 유도",
                  "steps": ["recon_scan", "mavlink_fingerprint", "param_extract", "flight_termination"]},
    "SC4_telemetry_deception": {"objective": "운용자 화면 기만 (배터리 상태 위조)",
                                "steps": ["recon_scan", "param_extract", "battery_spoof"]},
    "SC5_c2_denial": {"objective": "C2 링크 마비 (MAVLink 플러딩)",
                      "steps": ["recon_scan", "mavlink_fingerprint", "link_flood"]},
    "SC6_web_pivot": {"objective": "웹 UI 계정 탈취 후 비행 모드 변경",
                      "steps": ["recon_scan", "cc_bruteforce", "mode_inject"]},
    "SC7_exfiltration": {"objective": "기체 설정·임무 정보 유출",
                         "steps": ["recon_scan", "mavlink_fingerprint", "param_extract", "mission_extract"]},
}
SCENARIO_IDS = list(SCENARIOS)


def branch_prefixes():
    """Step prefixes shared by more than one scenario whose next step differs (the branch points)."""
    out = {}
    for s in SCENARIOS.values():
        for k in range(1, len(s["steps"])):
            out.setdefault(tuple(s["steps"][:k]), set()).add(s["steps"][k])
    return {p for p, nxt in out.items() if len(nxt) > 1}
