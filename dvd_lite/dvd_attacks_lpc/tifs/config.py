"""Single source of truth for paths, testbed addresses and experiment constants.

Every constant here is either a property of the testbed / autopilot (with its source) or a design choice that is
reported as such.  Nothing in this file is a tuned reward weight.
"""
import os
from pathlib import Path

# ----------------------------------------------------------------------------- paths
CODE = Path(__file__).resolve().parents[1]                    # dvd_lite/dvd_attacks_lpc
HOME = Path("/home/user/tifs") if os.geteuid() == 0 else Path.home() / "tifs"
DATA, RESULTS, LOGS, INFRA = HOME / "data", HOME / "results", HOME / "logs", HOME / "infra"
# end-to-end runs (pipeline/00_run_all.sh) write every output under their own run directory
DATA = Path(os.environ["TIFS_DATA"]) if os.environ.get("TIFS_DATA") else DATA
RESULTS = Path(os.environ["TIFS_RESULTS"]) if os.environ.get("TIFS_RESULTS") else RESULTS
SINGLE_DIR = DATA / "cti_raw"                  # 01 single-attack runs
SCENARIO_DIR = DATA / "cti_campaigns"          # 02 fixed-scenario runs
CLOSED_LOOP_DIR = DATA / "mtd_closed_loop"     # 08 closed-loop runs
WINDOWS_ALL = DATA / "cti_windows_all.csv"     # 03
CTI_EVAL_DIR = RESULTS / "cti_scenario_eval"   # 04
RESOURCE_COSTS = RESULTS / "mtd_resource_costs.json"   # 05
EFFECT_MATRIX = RESULTS / "mtd_effect_matrix.json"     # 06
POLICY_DIR = RESULTS / "multi_mtd"             # 07
VENV_PY = "/home/user/tifs/.venv/bin/python"   # scapy / sklearn / pymavlink (torch lives in /usr/bin/python3)

# ----------------------------------------------------------------------------- testbed (DVD-lite)
# TIFS_STACK=k (k >= 1) addresses one of the extra, identical DVD-lite stacks used to run closed-loop blocks in
# parallel (infra_stacks/): containers tifs-s{k}-<name>, bridge network tifs-s{k}-simulator on 10.(13+k).0.0/24, SIM
# API on the simulator's bridge address (no host port), its own hwsim radios, SSID Drone_Wifi_s{k} on its own
# channel. Unset or 0 = the original stack, every value below unchanged.
STACK = int(os.environ.get("TIFS_STACK", "0") or 0)
_PFX = f"tifs-s{STACK}-" if STACK else ""
NET3 = f"10.{13 + STACK}.0"                    # first three octets of the stack's wired subnet
FC, CC, GCS, SIM, ATTACKER = (_PFX + "flight-controller-lite", _PFX + "companion-computer-lite",
                              _PFX + "ground-control-station-lite", _PFX + "simulator-lite", _PFX + "attacker")
FC_IP, CC_IP, GCS_IP, SIM_IP, ATTACKER_IP = (f"{NET3}.2", f"{NET3}.3", f"{NET3}.4", f"{NET3}.5", f"{NET3}.240")
WIFI_SUBNET, CC_WIFI_IP, GCS_WIFI_IP = "192.168.13.0/24", "192.168.13.1", "192.168.13.14"   # inside the stack's netns
SIM_API = f"http://{SIM_IP}:8000" if STACK else "http://127.0.0.1:8000"   # /reset, /stage1..5
SIM_NETWORK = f"{_PFX}simulator"               # docker network; its bridge is br-simulator / br-tifs-s{k}
SIM_BRIDGE = f"br-tifs-s{STACK}" if STACK else "br-simulator"
WIFI_SSID = f"Drone_Wifi_s{STACK}" if STACK else "Drone_Wifi"
WIFI_CHANNEL = {0: 6, 1: 1, 2: 11, 3: 3, 4: 9}.get(STACK, 6)   # stack_up.sh CH
MAV_PORT, WEB_PORT, DECOY_PORT = 5760, 3000, 5770
GCS_UDP_PORT = 14550                           # router -> GCS (MAVProxy) telemetry
ALLOW_LIST = [FC_IP, GCS_IP, SIM_IP, WIFI_SUBNET, "127.0.0.0/8"]   # legitimate system members

# ----------------------------------------------------------------------------- harness version
# v1: closed loop as run for repetition 0 (no decision in the benign period; mechanisms applied in MECHS order)
# v2: closed loop decides from the start of the benign period; mechanisms applied quarantine / rate limit first, decoy
#     started without blocking the others; time each decision is in force is logged
# v3: v2 + quarantine in both directions, ip_shuffle also covers SSH (22), the Wi-Fi subnet is no longer allow-listed
#     as a whole (only the GCS and CC Wi-Fi addresses), battery_spoof scored by forged frames seen at the GCS.
#     Enabled for the whole testbed by the flag file below, so measurements in progress are never switched mid-run.
HARNESS_V3_FLAG = HOME / "harness_v3.enabled"
HARNESS_V3 = HARNESS_V3_FLAG.exists()
HARNESS_VERSION = "v3" if HARNESS_V3 else "v2"
if HARNESS_V3:
    ALLOW_LIST = [FC_IP, GCS_IP, SIM_IP, GCS_WIFI_IP, CC_WIFI_IP, "127.0.0.0/8"]
# extra allow-listed addresses for one measurement (comma separated), e.g. a registered ground device that is not
# online: the "allow-listed unidentified device" attacker condition. Set per process, never in the environment of a
# whole queue.
EXTRA_ALLOW = [a for a in os.environ.get("TIFS_EXTRA_ALLOW", "").split(",") if a]
ALLOW_LIST = ALLOW_LIST + EXTRA_ALLOW
SSH_PORT = 22

# ----------------------------------------------------------------------------- safety constants (sourced)
FS_GCS_TIMEOUT_S = 5.0     # ArduPilot FS_GCS_TIMEOUT default (ardupilot.org Copter parameter docs)
HEARTBEAT_HZ = 1.0         # MAVLink HEARTBEAT nominal rate (MAVLink common message set)

# ----------------------------------------------------------------------------- MTD mechanism catalogue
MECHS = ["ip_shuffle", "mav_port_hop", "mav_decoy", "web_port_hop", "rate_limit", "src_quarantine",
         "fc_stream_div", "wifi_psk_rot", "wifi_chan_hop"]
NETWORK_MECHS = {"ip_shuffle", "mav_port_hop", "mav_decoy", "web_port_hop", "rate_limit", "src_quarantine"}
MOVING_MECHS = {"ip_shuffle", "mav_port_hop", "web_port_hop", "fc_stream_div", "wifi_psk_rot", "wifi_chan_hop"}
WIFI_MECHS = {"wifi_psk_rot", "wifi_chan_hop"}          # drop the C2 link: refused in flight
LEVELS = [0.0, 0.5, 0.75, 1.0]                          # intensity levels the policy chooses from (0 = off)
RESOURCES = ["cc_cpu_s", "c2_bytes_s", "legit_unavail", "fc_param_writes_per_min"]


def move_period_s(level: float) -> float:
    """Re-randomisation period of a moving mechanism: level 0.5 -> 120 s, 1.0 -> 20 s (design choice, reported)."""
    return 220.0 - 200.0 * max(0.5, min(1.0, level))
