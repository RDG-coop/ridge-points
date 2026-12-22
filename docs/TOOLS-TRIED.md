# Outside tools tried

Published software and methods that were tried on our scans, or looked at closely, and what came of each. Check here
before building something new or proposing an outside tool. Add a line when you try one, kept or not, and say
why. The decisions themselves stay in `docs/DECISIONS.md`; this page is the record of what was tried.

## How to look for an existing tool

1. **This project's own record first**: this page, `docs/DECISIONS.md`, `docs/DESIGN.md`, the briefs
   (`docs/briefs/`), and the engine's notebook (`engine/docs/PIPELINE.md`, search it).
2. **Then outward**: GitHub and PyPI (by the task's words, e.g. "tree segmentation lidar"), the QGIS plugin list,
   PDAL's and GDAL's own filters, and a recent review paper on the task (they list the open tools and compare
   them).
3. **Before trying one**: its licence (permissive or GPL-compatible, `AGENTS.md` rule 10), what it needs installed
   (QGIS's Python can't install PyTorch from a plugin zip), when it was last updated, and what kind of scan it was
   made for (tripod, airborne, handheld).
4. **Try it on a small patch of a real site** in a separate environment, never in the plugin's, and compare it
   with ours on the same patch. Pictures as well as numbers.

## Trees

| When | Tool | What it does | Licence, needs | Result on our scans | Kept? |
|---|---|---|---|---|---|
| 2026-12-06 | Wang et al. 2021, graph pathing | Shortest path from each point down to a trunk base | No code published; our own version | 714 trees over 16 ft (ours 133), the big tree only 20% in one piece | Its walk-down from the tops is borrowed (`crowns3d.py`) |
| 2026-12-06 | treeiso (Xi & Degenhardt) | Cut-pursuit segmentation in 3 stages | Needs cut-pursuit | 255 trees, 85 trunks sharing a tree, big tree 17% whole | No |
| 2026-12-06 | TLS2trees (Wilkes et al.) with FSCT | Wood and leaf labels by deep learning, then a graph from the stems | PyTorch, torch-geometric | 64 trees, 86 trunks sharing a tree, big tree 69% whole | No (its ideas fed the ring stacking) |
| 2026-12-06 | Lidar AI Classifier (Kharroubi), QGIS plugin | SegFormer classes: ground, vegetation, building | PyTorch | Classes only, no tree IDs | No |
| 2026-12-06 | pointtree's treeX ("E") | Tree segmentation | PyTorch | Best on the big tree (Fen) | No: can't ship in a QGIS zip |
| 2026-12-06 | dendromatics (3DFin's library) for DBH | Circle fits on trunk slices | GPL-3.0; doesn't install from a QGIS plugin | Not run then | Our own robust fit instead (`stems.py`) |
| 2026-12-17 | FSCT (Krisanski et al.), on its own | Wood, leaf and ground labels by deep learning; trunk positions, DBH, height, volume | GPL-3.0; PyTorch; last updated 2022 | Farmhouse patch, see below: fewer trunks than ours, 3 false ones on walls, but **diameters agree with ours within about 2 in** | No; possible as an occasional outside check of our DBH |
| 2026-12-17 | 3DFin 0.6 (dendromatics 0.7) | Trunk positions and DBH from tripod scans | GPL-3.0 | Farmhouse patch: 6 trunk positions, **no diameters** (it needs trunks seen from all sides) | No |
| looked at 2026-12-17 | TreeQSM (Tampere University) | Cylinder models of one tree already cut out, for volume and biomass | MATLAB | Not run: needs one tree already separated, and MATLAB | No |

All of December's runs were on the same patch of one ground scan (130 trunks), and Fen judged ours
clearly best after looking at all of them in a viewer.

### The FSCT and 3DFin trial (2026-12-17)

**Why**: Fen asked whether trees can be found well enough to estimate biomass (Lau et al. 2019, *Forests*
10(6):527: tripod scans, TreeQSM, biomass from DBH, wood density and crown size). Biomass rests on DBH, so the
question was whether either tool finds more trunks or better diameters than ours.

**How**: each tool run as published (no rebuilding from the papers), each in its own Python environment outside
the plugin, on a 100 × 100 ft patch of the Farmhouse ground scan holding 26 of our trees (19 with a measured trunk,
7 crowns with no trunk found). FSCT on the processor (no graphics card), about 4 minutes for the patch. 3DFin with
its own ground, with our ground heights, on the full-density cloud, and with settings loosened for handheld scans.
Trunks counted as the same within 1 m (3.3 ft).

| | Ours | FSCT | 3DFin |
|---|---|---|---|
| Trunks found | 19 | 11 | 6 |
| Matching one of ours | n/a | 7 | 3 |
| With a diameter | 19 | 11 | 0 |

- **FSCT's diameters agree with ours**: on the 7 trunks both found, FSCT minus ours has a median of -0.4 in and
  an average size of 2 in. It is an independent method, so this supports our DBH.
- **FSCT missed our three biggest trunks** (45, 44 and 33 in) and 7 smaller ones. Of its 4 trunks that aren't
  ours, 3 stand on walls or fences (false); the fourth is in a shrub, where 3DFin also put one (not yet checked by
  Fen). None falls under our 7 crowns with no trunk, so it doesn't fill our gaps.
- **3DFin measured no diameters** in any of the four runs. Its circle fit needs points on more than half of a
  trunk's sides (9 of 16 sectors); a handheld walk sees about a third to four fifths of each trunk, about 50 to 170
  points in a 20 cm slice at breast height. Its own ground model also failed on the sloping patch.
- **To run at all, FSCT needed three small fixes** for current libraries (PyTorch Geometric renamed `PointConv`;
  pandas 3 changed two calls). Its model loads with mismatches allowed, so we checked that all 114 of its parts
  loaded.
- **Not tested**: more than one patch; FSCT with a graphics card (its author says the labels are worse on the
  processor); FSCT on a whole site (about 45 minutes on the processor, estimated); 3DFin tuned further. FSCT was
  trained on forest scans, not yards.

**Outcome**: neither is built in. Neither finds more real trunks than ours, and neither can ship in the plugin
zip (FSCT needs PyTorch; it could only run in the engine's environment). FSCT stays an option as an occasional
check of our diameters, for example before biomass figures are relied on. Better trunk finding comes from our
own crowns with no trunk, in the tree review pages.

**Biomass** (not built; a new field would change the contract, which needs Fen first): from DBH, crown width and
a species group, by published equations (for US trees: Jenkins et al. 2003 or Chojnacky et al. 2014).
Expect about ±30% per tree; a site's total is much better than any one tree.

## Buildings

| When | Tool | What it does | Licence, needs | Result on our scans | Kept? |
|---|---|---|---|---|---|
| 0.6 | roofer (TU Delft, 3DBAG) | Roof faces from roof points | Installed from the panel (`roofer.py`) | Fen preferred its faces to our own gable fitting | **Yes**, for the faces; checked against the points afterwards |

## Scan building (the engine)

The engine's outside tools (KISS-ICP, Open3D, COLMAP and others) and what was tried there are in
`engine/docs/DECISIONS.md` and `engine/docs/PIPELINE.md`.
