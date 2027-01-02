# Figure rules (IEEE TIFS)

All figures are drawn by shared code: `tifs/plotting/style.py` (style) and `tifs/plotting/annotate.py` (markings).
Paper figures: `tools/make_figures.py` → `results/figures_ieee/fig_<name>.png` (600 dpi) + `.pdf` (vector), with
`captions.json` and `figures_gallery.html`. The live page (`tools/live_dashboard.py`) and the notebook use the same
modules (`S.use(screen=True)` for the browser: same look, 9 pt text, figures scaled to the column).

Time-course, mission and trade-off figures: `tools/plot_time_course.py FIGDIR` (data: `tools/time_course_data.py`).
It draws each figure twice from one piece of code: `paper_en/` (7.16 in, 7 to 8 pt) and `slide_ko/` (12 in, 18 pt and more).
No figure picks its own colours, fonts or sizes.  Checked against the IEEE Author Center page "Resolution and Size"
(3.5 / 7.16 in, above 300 dpi colour, vector preferred), 2027-01-02.

## Policies and mechanisms (`S.POLICY`, `S.MECH`): one look in every figure

| Entity | Colour | Line | Marker |
|---|---|---|---|
| PPO+CTI | blue #0072B2, 1.8 x width | solid | circle |
| PPO without CTI | orange #C84E00 | short dash | square |
| CTI stage rule | purple #8E4585 | dash-dot | triangle |
| constant rate | black #111111 | long dash | diamond |
| no MTD | grey #8A8A8A | dots | cross |
| other learners (context) | grey #8A8A8A, thin | solid | own shape |

The three hues pass the all-pairs colour-blind check of the dataviz validator (the blue and purple pair only together with
line or marker, which they always have).  An earlier version of a policy keeps the colour and is called "earlier ...".
Every figure says whether its numbers are measured or simulated: on a slide in the line under the title, in the paper in the
caption.  A slide's title is the finding (`S.headline`); a paper figure has none.

## Style

| Item | Rule |
|---|---|
| Base | matplotlib + SciencePlots `['science', 'ieee', 'no-latex']`; seaborn for box/strip plots and heatmaps |
| Size | single column 3.5 in, double column 7.16 in (`S.figure("single" / "double", aspect)`) |
| Text | Times New Roman 8 pt (ticks 7 pt, legend 7 pt); sub-figure labels (a), (b) in bold at top left |
| Axes | every axis has a title with its unit in parentheses, e.g. *Round-trip time, Wi-Fi C2 path (ms)*; ticks outward, no top or right frame line; light grid |
| Series | colour (Okabe–Ito, colour-blind safe) **and** marker shape **and** line style differ (`S.series(i)` or `S.series(0, key, order)`), so the figure reads in greyscale; bars add hatching (`S.hatch_for(i)`) |
| Identity | a model / policy / mechanism keeps the same colour and marker in every figure (`order=MODELS`) |
| Output | PNG 600 dpi + PDF with embedded TrueType fonts (fonttype 42) |

## Marking rules (`annotate.py`)

| Mark | Meaning | Function |
|---|---|---|
| ★ star | inflection / turning point, or a transition event (attack start, detection, MTD applied, recovery complete) | `mark_inflections(ax, x, y, method=...)`, `star(ax, x, y, text)` |
| ▼ | minimum (largest degradation), value printed | `mark_extrema(ax, x, y, ("min",))` |
| ▲ | maximum, value printed | `mark_extrema(ax, x, y, ("max",))` |
| dotted vertical line + light grey band, name on top | phase boundary and phase (pre / attack / MTD / post) | `phases(ax, [(name, a, b), ...])` |
| `*` `**` `***` (`n.s.`) | p < 0.05 / 0.01 / 0.001 for a pair of bars or boxes; the test is named in the caption | `sig_bracket(ax, x1, x2, y, p)`, `p_stars(p)`, `paired_test(a, b)` |
| shaded band / error bar | 95 % confidence interval (t distribution), n in legend or caption | `ci95(values)` |
| shaded area under Q = 1 | resilience loss area (Bruneau et al., 2003); `t_attack`, `t_detect`, `t_respond`, `t_recover` starred | `resilience(ax, t, q, ...)` |
| dashed vertical line in an ECDF | 95th percentile, value printed | `ecdf(ax, x)` |

How inflection points are found (state it in the caption):

* **second-difference**: moving-average smoothing (3 points), then the sign change of the second difference;
  second differences below 2 % of the largest one are ignored so noise does not create stars. Use for Q(t) and time series.
* **knee** (Kneedle): the point of largest distance to the chord between the first and last point. Use for
  saturating curves such as accuracy vs. attack steps seen.

Paired tests: Wilcoxon signed-rank for ≥ 6 pairs, otherwise paired t-test; pairs are seeds, folds or runs.

## Figure forms

| Content | Form |
|---|---|
| identification by steps seen | lines + markers per model, 95 % CI band, prefix bound dashed, ★ knee |
| model comparison | grouped bars + 95 % CI, hatching, significance stars vs. baseline |
| confusion | row-normalised heatmap (greys) with counts |
| calibration | reliability diagram, marker area ∝ bin size, ECE in legend |
| latency / jitter / PDV | ECDF with p95 lines; per-phase box + strip plots with a paired test |
| MTD actions | mechanism × time heatmap (event raster), attack-step starts as dotted lines, ★ first action |
| resilience | Q(t) with loss area, phase bands, ▼ minimum, ★ events |
