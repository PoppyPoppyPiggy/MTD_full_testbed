"""Attack techniques reproduced from the Damn Vulnerable Drone wiki and their ATT&CK tactic stage."""

STAGE = {
    "benign": "BENIGN",
    "recon_scan": "RECON",                 # TA0043 Reconnaissance / Active Scanning
    "mavlink_fingerprint": "DISCOVERY",    # TA0007 Discovery
    "cc_bruteforce": "CRED",               # TA0006 Credential Access (brute force)
    "param_extract": "COLLECT",            # TA0009 Collection / ICS T0801 Monitor Process State
    "mission_extract": "COLLECT",
    "waypoint_inject": "MANIP",            # ICS T0831 Manipulation of Control
    "mode_inject": "MANIP",
    "battery_spoof": "MANIP",              # ICS T0832 Manipulation of View
    "flight_termination": "IMPACT",        # ICS T0880 Loss of Safety / T0827 Loss of Control
    "link_flood": "IMPACT",                # ICS T0814 Denial of Service
}
STAGES = ["BENIGN", "RECON", "DISCOVERY", "CRED", "COLLECT", "MANIP", "IMPACT"]
TECHNIQUES = [t for t in STAGE if t != "benign"]
CHANGES_VEHICLE = {t for t, s in STAGE.items() if s in ("MANIP", "IMPACT")}   # ground truth read from the FC

# default attack rates (Hz) used by the collectors; scenario runs scale them by U(0.5, 1.5)
DEFAULT_RATE = {"recon_scan": 1.0, "mavlink_fingerprint": 1.0, "cc_bruteforce": 4.0, "param_extract": 1.0,
                "mission_extract": 1.0, "waypoint_inject": 1.0, "mode_inject": 0.5,
                "flight_termination": 1.0, "link_flood": 200.0, "battery_spoof": 5.0}
