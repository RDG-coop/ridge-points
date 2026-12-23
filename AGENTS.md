# Ridge Points: the briefing for everyone who works on it (people and agents)

Start here, then `docs/README.md` (the road map). This file is the same for every contributor and every coding
agent (Claude Code, Codex, Cursor, …); the maintainers' own build cycle is in `docs/MAINTAINING.md`.

## What it is

Ridge Points, a QGIS plugin by Regenerative Design Group (RDG), takes **raw lidar** (handheld Raven recordings,
and airborne scans from the state or USGS) and makes **located, aligned, coloured and classified point clouds**,
with the ground, buildings and trees found in them. Three parts in one repository:

- **the core** (`core/`): finds ground, buildings and trees. Runs inside QGIS's own Python; no QGIS imports.
- **the engine** (`engine/`): builds scans from Raven recordings, places and merges them, cleans them, and holds
  the add-ons (mesh, splats). A stand-alone program with its own Python environment.
- **the plugin** (`qgis/`): one QGIS panel over both.

It is separate from **Ridge**, RDG's landscape design system: Ridge Points writes ordinary files (labelled point
clouds, a GeoPackage, a ground raster) and Ridge reads them, by **the contract** (`docs/CONTRACT.md`). Neither
imports the other's code. It must work on any point cloud in QGIS, with or without Ridge, and the core must work
with no engine installed.

## Rules for everyone

1. **Only the maintainers merge into `main` and release.** The repository is `RDG-coop/ridge-points`; everyone,
   the maintainers included, forks it, works on a branch and opens a pull request into its `main`. Fen merges
   contributors' pull requests; the maintainers' Claude merges its own builds' (`docs/MAINTAINING.md`).
2. **A brief on every pull request** (`docs/briefs/`, the contract below).
3. **No private information in the repository**, for anyone: no email addresses (use GitHub's private noreply
   address for commits), no client or site names (the docs and tests use neutral site names: Farmhouse,
   Newbuild, Woodland, …), no computer or cloud-drive paths, no real places (a made-up site sits at a made-up
   coordinate, never near a real one), no real scans or results from them. When you paste
   diagnostics into an issue, shorten the paths first.
4. **A Raven recording's `project_parameters.json` holds an NTRIP login.** Never print it, copy it, log it or
   commit it. The code never reads it.
5. **Real scans stay private.** Tests use made-up clouds (`core/tests/sites.py`); `.gitignore` blocks point
   cloud and raster files. Review pages and review packages never go on GitHub.
6. **Sources are only read.** Nothing is written into a recording's folder or beside raw data.
7. **Keep to the working principles** (below). Every change is checked against them.
8. **Settled decisions are not reopened without Fen** (the "Settled" list at the top of `docs/DECISIONS.md`).
9. **Say what you did not test.** A passing test is not proof that it works on real scans.
10. **Dependencies are permissive only** (MIT, BSD, Apache) or GPL-compatible; the project is GPL-3.0
    (`LICENSE`, `NOTICE`). RayStudio's programs are never opened or decompiled; only its files are read.

## Working principles (Fen's list; check every change against it)

1. **Leverage existing components.** PDAL, GDAL and QGIS before new code; our own only where nothing fits or
   installing it would break the zip install.
2. **Verify headless before sending.** Run the tests (and real scans, where it matters), and look at pictures of
   the results.
3. **Classes where there is identity or state** (jobs, scans, grids, reports); plain functions for calculations.
4. **Never fail silently.** If something can't be done, or was skipped or removed, say so in plain words, with
   how many and why. Never write a made-up value: leave it empty and say why.
5. **Units are explicit.** Every height and width is in the CRS's own units, and the output says which. The US
   survey foot is never confused with the international foot.
6. **Real progress.** Long runs report a real percentage and what is happening (`points_core.progress`).
7. **Every reported bug gets a test that reproduces it before it is fixed.**
8. **Nothing is done again unless what it depends on changed** (costly steps keyed by their inputs).
9. **Plain-language status text** in the interface and the run report.
10. **Check in before any major rewrite or design change**, with options and a recommendation.
11. **The source cloud is never changed.** Outputs go beside it or in a chosen folder, and the plugin says where.
12. **One-way handoff.** The plugin writes; Ridge reads. Ridge's terrain stays Ridge's.

## The contract for briefs and pull requests

**A brief** (`docs/briefs/YYYY-MM-DD-<author>-<topic>.md`, from `docs/briefs/_TEMPLATE.md`): one new file per
piece of work, written by you about your work only, so briefs never conflict. It says:
- **Asked for**: what was asked, in the asker's words where possible (whose input it was).
- **Done**: what changed, in the order it was done.
- **Decisions**: what you decided and why. Proposed decisions go here; the maintainers record them in
  `docs/DECISIONS.md` when they merge.
- **Tested**: how, on what, and **what was not tested**.
- **Open**: what is left, and questions for the maintainers.

**A pull request** (the template fills in when you open one): a short summary; the brief's path; the tests run and
their result; which documents changed; the checklist.

**What a contributor changes, and what they leave to the maintainers**:
- You change code, tests, `docs/ARCHITECTURE.md` and `docs/DESIGN.md` where your work changes how things work,
  `docs/SCANNING-TECHNIQUE.md` when processing teaches something about scanning (the rule only; change its
  Amended date), and your own brief.
- The maintainers alone write `docs/DECISIONS.md`, `docs/CHANGELOG.md` and `docs/STATUS.md`, bump the version,
  build and release. A change to **the contract** (`docs/CONTRACT.md`) needs Fen first: Ridge depends on it.

## Map of the code

| Path | What |
|---|---|
| **The core** `core/src/points_core/` | All logic: pure Python on numpy and GDAL (both ship with QGIS); runs PDAL through `pdaltools`. No QGIS imports, tested with plain pytest. |
| `site.py`, `steps.py` | `SiteJob`: a run, its parts in order, the GeoPackage and the list of what was made; each costly step done again only when something it depends on changed. |
| `site_ground.py`, `site_buildings.py`, `site_trees.py`, `site_clouds.py` | The run's parts: heights above the ground, buildings, trees, the labelled clouds. |
| `ground.py`, `checks.py` | Step 1, the blended ground; step 0, the unit and height checks. |
| `buildings.py`, `roofs.py`, `roofer.py`, `shells.py`, `scanbuildings.py` | Buildings: from the airborne roofs (roofer for the faces), shells (walls, roof faces, outline), and from the ground scan's walls. |
| `trees.py`, `trunks.py`, `taper.py`, `stems.py`, `crowns3d.py`, `edits.py` | Trees: canopy, trunks traced from the ground up, their widths held to narrow going up, crowns in 3D, and a person's tree edits. |
| `pipelines.py`, `runner.py`, `pdaltools.py` | The PDAL pipelines, the one place PDAL is run, and finding PDAL (`pdaltools` and `progress` started from Ridge's and may differ). |
| `grids.py`, `rasterops.py`, `lasheader.py`, `lasraw.py`, `units.py` | Rasters, raster calculations, LAS headers and plain LAS reading without laspy, the CRS's units. |
| `brush.py` | Brush, the Gaussian splat trainer: found, or installed from its releases with its fingerprint checked. |
| `inputs.py`, `heights.py`, `geokeys.py` | Whatever is put in, made ready to work on (each input gets only what it still needs); the heights' unit told from the laser beams' slant; a coordinate system kept as GeoTIFF keys. |
| `convert.py`, `airborne.py` | Bringing a cloud into the project's coordinate system (heights checked); finding and downloading USGS airborne lidar. |
| `assess.py` | Looking at the inputs before anything runs, in plain words. |
| `inuse.py` | Finished files held open by another program (Windows): said plainly, and replaced safely. |
| `ties.py` | Transform points picked in the panel: which comes next, and saving them as a GeoPackage. |
| `adjust.py` | Nudging or shearing the finished ground scan (transform points, the airborne ground), with Undo. |
| `gpkg.py`, `report.py`, `progress.py`, `log.py` | The GeoPackage Ridge reads; the run's report; progress; the rolling diagnostics file in the project folder. |
| `panel.py` | The panel described once (sections, fields, defaults, the status line, diagnostics). |
| `climb.py` | Following a known trunk on up, as high as its bark shows (the trunk review; not in a run yet). |
| `overall.py` | A whole run as steps ("Step 3 of 10") and about how long is left. |
| `layout.py` | A project's folders (contract 6.0: what a person opens on top, the rest in `backend/`), and moving an earlier version's project into them. |
| `names.py` | What the result files are called, and taking away the same results under earlier names. |
| `groundphoto.py` | The ground photo from the plugin's side: the ground to lay the photos on, the engine's part run, the GeoTIFF. |
| `engine.py`, `needs.py`, `home.py`, `tidy.py` | The scan engine from the plugin's side; what is missing on this computer; where installs go; clearing working files. |
| **The plugin** `qgis/ridge_points/` | `plugin.py` (the toolbar button), `dock.py` (the panel: drawing it, its inputs and values kept with the project), one module per step: `step_inputs.py`, `step_assess.py`, `step_run.py`, `step_results.py`, `step_post.py`, `step_advanced.py`; `tasks.py` (what runs in the background), `look.py` (how results are drawn), `picking.py` (the window that walks a person through picking transform points on the map), `parts.py` and `panel_qt.py` (the form parts; the second started from Ridge's and may differ), `guide.py` (the field guide PDF). Thin: inputs in, `SiteJob` in a background task, layers out. |
| **The engine** `engine/src/points_engine/` | `stages.py` (every stage registered once), `sources.py` (recordings, plain clouds), `jobs.py` (restartable runs, `job.json`), `content.py` (what each stage wrote and was made from, by content: what decides whether it is made again), `site.py` (several scans: build, check, correct, merge; `site.json`), `__main__.py` (the command line). |
| `engine/src/points_engine/scan/` | The stages, one module each (their own style; excluded from ruff until touched). Building a scan: `ingest`, `ingest_pointcloud` (a cloud, not a recording), `masks`, `person_masks`, `trajectory`, `georeference`, `ppk`, `refine`, `refine_cameras`, `colorize`, `asmeasured`, `clean`, `planes`. Placing it: `align_3dep`, `fetch_3dep`, `dem_height`, `place_ties`, `ties_height`, `locate` (one scan tried where its points put it), `reference`, `export_geo`. Correcting it: `path_height`, `path_correct`, `cut_drift`, `level`, `plumb`, `shear`, `revisit_check`, `seen_twice`. How it was walked: `technique`. Merging: `merge_scans`, `merge_walls`, `gis_export`, `gis_paths`, `quality`, `cloud_quality`, `compare_reference`. Add-ons: `ground_photo`, `mesh`, `boxatlas`, `cables`, `texture`, `export_colmap`, `splats`, `surface_splats`, `trim_splats`, `splat_render`, `compare_splats`, `sky`, `check_render`, `to_feet`. Shared: `common`, `config`, `pcd`, `report`, `runlog`, `run` (the runner). |
| `engine/blender/` | Scripts that run inside Blender (importing a scan, comparing splats). |
| **Tests** `core/tests/`, `engine/tests/` | pytest for the core (`fakepdal.py` and `fakeroofer.py` stand in where PDAL or roofer is missing); unittest for the engine (needs KISS-ICP and Open3D). |
| **Tools** `tools/` | `build.py` (the plugin zip), `test.py` (all tests and checks), `check_docs.py` (the docs check), `check_private.py` (private words, from the maintainers' list kept outside the repository), `make_golden.py` (the made-up results file both projects' tests read). On GitHub, `.github/workflows/checks.yml` runs the core's tests and these checks on every pull request. |

## Versions

The version is in `qgis/ridge_points/metadata.txt` (`version=`), `core/src/points_core/__init__.py`,
`engine/src/points_engine/__init__.py` and `pyproject.toml`; `tools/build.py` refuses a build when they differ.
Only the maintainers change it.

## Commands

    python tools/test.py              # every test and check (run before a pull request)
    python tools/test.py -k ground    # a quick check while working
    python tools/build.py             # the plugin zip into dist/
    PYTHONPATH=engine/src python -m points_engine check    # what the engine has to work with
    PYTHONPATH=engine/src python -m points_engine site --scans <recording> ... --out <dir> --epsg <N>
