#!/usr/bin/env bash
# Rebuild all revised figures from the originals. Run from this folder.
set -e
S=scripts; O=original; V=revised; M=marked
python3 $S/edit_fig1_base.py $O/fig_1.png /tmp/fig_1_base.png $M/fig_1_marked_pass1.png
python3 $S/edit_fig1_extra.py /tmp/fig_1_base.png $V/fig_1_revised.png $M/fig_1_marked_pass2.png
python3 $S/edit_fig1_v2.py $V/fig_1_revised.png $V/fig_1_revised_v2.png $M/fig_1_revised_v2_marked.png
for n in 2 3 4 6; do python3 $S/edit_fig$n.py $O/fig_$n.png $V/fig_${n}_revised.png $M/fig_${n}_revised_marked.png; done
python3 $S/fig5_state_model.py $V/fig_5_revised
# Results (Figs. 7-10): real data once v11 runs finish, otherwise a watermarked preview
if [ -n "$RESULTS_DIR" ]; then python3 $S/plot_results_v11.py --data "$RESULTS_DIR" --out results;
else python3 $S/plot_results_v11.py --demo --out results_preview; fi
