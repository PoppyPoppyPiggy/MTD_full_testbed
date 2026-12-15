"""Fig. 2 (Phase 1: CTI Collecting) — edit the original PNG in place."""
import sys
sys.path.insert(0, sys.path[0])
from figedit import Fig, retext, FB, FR

src, out, outm = sys.argv[1:4]
F = Fig(src)
W = (255, 255, 255, 255)
G = (242, 242, 242, 255)
BODY, TITLE = 52, 53

# 1 Step 1 title + tactic boxes follow the DVD scenarios (SC1-SC7)
retext(F, (30, 145, 1905, 225), 'Step 1. Select DVD Attack Scenarios by ATT&CK Tactic', TITLE, FB, bg=W)
F.mark((24, 138, 1913, 230), 1)
tactics = {
    (60, 246, 648, 333): 'Reconnaissance', (693, 243, 1280, 330): 'Discovery', (1314, 248, 1902, 336): 'Credential Access',
    (60, 356, 648, 443): 'Collection', (693, 356, 1280, 445): 'Exfiltration', (1314, 356, 1902, 443): 'Impact',
}
for r, s in tactics.items():
    retext(F, r, s, BODY, FR, bg=W)
F.mark((50, 240, 1910, 452), 2)

# 3 Step 2 title: name the testbed
retext(F, (45, 540, 1880, 625), 'Step 2. Scenario-based Attack Testing on DVD Testbed (UASs)', TITLE, FB, bg=W)
F.mark((36, 532, 1890, 632), 3)

# 4 component names
retext(F, (118, 852, 815, 935), 'ArduPilot SITL', BODY, FR, bg=W)
retext(F, (502, 967, 826, 1063), 'MAVProxy', BODY, FR, bg=W)
F.fill((300, 1112, 452, 1158), W)
F.text((446, 1134), 'SERIAL', 35, FR, anchor='rm')
for (x0, y0, x1, y1), t in [((112, 1356, 446, 1450), 'Video Stream'), ((488, 1362, 822, 1456), 'Wi-Fi Network')]:
    F.fill((x0 - 6, y0 - 4, x1 + 6, y1 + 4), G)
    F.dashed_rect((x0 + 4, y0 + 4, x1 - 4, y1 - 4), fill=W)
    F.text(((x0 + x1) / 2, (y0 + y1) / 2), t, 46, FR, anchor='mm')
F.mark((100, 850, 840, 1460), 4)

# 5 attacker node (DVD attacker container) and its attack path to the CC-GCS link
RED = (192, 0, 0, 255)
F.fill((1083, 668, 1849, 822), W)
for k in range(6):
    F.d.rectangle([1083 + k, 668 + k, 1848 - k, 821 - k], outline=(0, 0, 0, 255))
F.text((1466, 707), 'Attacker Container', 46, FB, anchor='mm')
F.dashed_rect((1112, 740, 1820, 806), fill=W)
F.text((1466, 773), 'Scenarios SC1–SC7, Levels L0–L4', 41, FR, anchor='mm')
F.d.line([(1083, 760), (985, 760)], fill=RED, width=7)
F.arrow((985, 757), (985, 1284), color=RED, w=7, head=26)
F.mark((960, 660, 1856, 1290), 5)

# 6 Step 3 title + log sources (adds ground-truth labels, pcap)
retext(F, (45, 1650, 1880, 1738), 'Step 3. Logging Attack Effects and Defender Observations', TITLE, FB, bg=W)
F.fill((45, 1872, 1880, 1962), G)
for (x0, x1), s in zip([(60, 632), (670, 1244), (1277, 1849)],
                       ['Telemetry Log', 'Network Traffic (pcap)', 'Ground Truth (FC State)']):
    F.dashed_rect((x0, 1880, x1, 1953), fill=W)
    F.text(((x0 + x1) / 2, 1917), s, BODY - 4, FR, anchor='mm', maxw=x1 - x0 - 24)
F.mark((40, 1645, 1885, 1960), 6)

F.save(out, outm)
print('ok')
