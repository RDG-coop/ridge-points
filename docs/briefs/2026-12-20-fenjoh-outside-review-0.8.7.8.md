# Outside review of Ridge Points 0.8.7.8 (20 Dec 2026): the contract with Ridge, and the code's shape

- **Date**: 2026-12-20
- **Author**: fenjoh, with Claude (an outside instance, not the maintainers')
- **Branch**: none (review only: no code was changed)
- **Ridge Points version it starts from**: 0.8.7.8, commit `ba53f7b` (main)

For Fen and the maintainers' instance. The matching brief for Ridge is in its repository
(`docs/briefs/2026-12-20-claude-outside-review-0.102.md`); work items there are R1 to R9, here P1 to P6.

## Asked for

Fen, of an outside instance reviewing both repositories: "I'm including both projects here, because Ridge Points
passes to Ridge in an increasingly important way, so while I'm trying to keep them separate, I'd like to be sure
the workflow is good and the foundation is solid on both." Also: architecture, performance, object-oriented and
SOLID structure, ahead of "working on this project with multiple parties soon".

## Done

Nothing was changed. Ridge Points was **read, not run**: its core, its engine's registry, its panel, its documents,
and Ridge's reader (`ridge_core/fromscan.py` at Ridge 0.102.0). Sizes and differences were counted by script.

What is sound, and should be kept as the handoff grows:

- The one-way handoff of ordinary files; neither repository imports the other.
- "Refusing is a normal outcome", tiers, and never a made-up value.
- The engine's stage registry: a stage is one `register` call that says what it reads.
- `SiteJob._cached`: a costly step keyed by what it was made from.

What is at risk:

1. **The contract's version no longer says what is in the files.** `CONTRACT.md` says version 5 of 6 Dec. Since then
   the GeoPackage has had three names; the clouds and the ground raster were renamed; `crowns_outside`,
   `crown_from`, `roof_from` and `settings.area` were added. The `run_info` table still reads "this document's
   version (1)". The decision of 261219 kept 5 because Ridge refuses a version it does not know: the cause is on
   Ridge's side, and R2 there removes it.
2. **Ridge finds the files by guessing their names.** Its reader holds seven folder-and-pattern pairs for the
   GeoPackage, and looks for each labelled cloud as the source's name plus `_points.copc.laz` or `_pcc.copc.laz`.
   The clouds have been `<site>_airborne_classified.copc.laz`, `<source>_classified.copc.laz` and
   `<code>_scan_final.copc.laz` since 0.8.7.5, and Ridge 0.102.0 names none of them. As read, Ridge finds no
   labelled cloud for a current run. To be tried on a real run.
3. **`run_info.sources` holds each input's full path** on the computer that ran the job (`site.py`, "sources":
   `s.header.path`). On a shared drive another computer has other paths; and a full path is one computer's fact
   inside a file meant to be shared.
4. **Each side tests against its own idea of the other.** Ridge's tests read a GeoPackage Ridge writes itself;
   this repository's tests write files Ridge's tests never read.
5. **The contract is prose with its history in it**: layers, fields, dated remarks and the folder layout
   interleaved. Nothing checks `gpkg.py` or Ridge's reader against it.
6. **Three files are copies "kept in step" with Ridge's** and are not: `pdaltools.py` differs from Ridge's by 172
   diff lines, `panel_qt.py` by 1,507.
7. **Two classes are growing the way Ridge's did**: `SiteJob` is 1,631 lines (`_trees` 444, `run` 315,
   `_roofs` 262); `RidgePointsDock` is 2,936 lines and 141 methods.
8. **A stage is out of date by the clock**: when a stage it reads finished after it did. A stage run again to the
   same result makes everything after it out of date. `reads` is kept in step with each module by hand (the tests
   check the table's shape, not the code).
9. **No automated checks on a pull request**: `.github/` holds the templates and `CODEOWNERS`, no workflow.

## The work, in order

Each is its own piece of work with its own brief. P1 to P3 change the contract: **Fen first** (rule in
`AGENTS.md`), and Ridge's side is R2.

**P1. Contract 6: a version in two parts.** *Small.*
- `contract_version` as major and minor (a second field, or "6.0"). Major: a reader must change. Minor: something
  was added. Ridge then accepts any minor of a major it knows, so an addition no longer forces the choice between
  a refused file and a silent change.
- Everything added since 6 Dec is written down as what 6.0 holds.

**P2. An outputs list in `run_info`.** *Small.*
- For every file a run made: its role (`categories`, `ground`, `cloud:airborne`, `cloud:scan`,
  `cloud:scan_final`, `paths` …), its path **relative to the GeoPackage**, and a fingerprint.
- `sources` keeps each input's role and file name, with a relative path where the input is under the project
  folder and the name alone where it is not.
- Done when: Ridge needs no file name of Ridge Points' in its code for a 6.0 run, and `names.py` can change a
  name without a word to Ridge.

**P3. One golden GeoPackage, read by both suites.** *Small.*
- Made by this repository's own `gpkg.write` on a made-up site (`core/tests/sites.py`): trees of both methods,
  trunks, a building with walls, wall faces, roofs and a roof step, `crowns_outside`, the outputs list. Nothing
  from a real scan.
- Published with each release (or committed, if small); Ridge's core suite reads it (R2).
- Done when: a change here that Ridge cannot read fails a Ridge test the day it is made.

**P4. The contract as a table that is tested.** *Medium.*
- One machine-readable table of layers and fields: name, type, unit, since which version, required or not.
  `gpkg.py` is tested against it here; Ridge's reader against the same table there.
- `CONTRACT.md` is that table plus short notes; the dated history moves to the changelog.

**P5. Checks on pull requests; the copied files settled.** *Small.*
- `python tools/test.py` for the core (made-up clouds, `fakepdal`, `fakeroofer`), `ruff`, `check_docs.py` and
  `check_private.py` on Linux, on every pull request. The engine's tests stay with the maintainers (KISS-ICP,
  Open3D).
- `pdaltools.py`, `progress.py`, `panel_qt.py`: either one small shared package copied into both repositories at
  build with a check that fails when they differ, or the words "kept in step" taken out and the files left to
  differ on purpose. Turned down: importing Ridge (against the Settled one-way handoff).

**P6. `SiteJob` and the panel in parts; stages by content.** *Medium, as each is touched.*
- Ground, buildings and trees each a step class with its `_cached` key beside it; `SiteJob.run` orders them.
  The dock split by section, as the panel's description already is.
- A stage's done marker carries a fingerprint of what it wrote; a stage is out of date when a fingerprint it read
  changed, not when a time did. A test that each stage's module opens only what its `reads` names.

## Decisions

Proposed, for Fen. None is made by this brief.

- **Reopens the decision of 261219** ("contract version stays 5; Ridge refuses versions it doesn't know"): with
  P1 and Ridge's R2 the reason for it goes, and the version can say what the files hold again.
- **A change to the contract** (P1, P2, P4): needs Fen first, and the Ridge thread told.
- **Supports the Settled one-way handoff**: nothing here has either repository import the other. The golden file
  and the table are files, not code.
- Not proposed: any change to how ground, buildings or trees are found. That was not reviewed.

## Tested

Nothing was run in this repository. Counted by script: class and function sizes; the differences between the
copied files and Ridge's. Finding 2 is read from `names.py`, `site.py`, `CONTRACT.md` and Ridge's `fromscan.py`.

**What was not tested**: the core's tests and the engine's; any run on made-up or real clouds; the plugin in QGIS;
the Mac and Windows installs; a real `Ridge Points Categories` file opened in Ridge. Not reviewed: the methods of
DESIGN.md (ground, roofs, trunks, crowns), the engine's stages one by one, the splat and mesh add-ons.

## Open

- Fen: go for contract 6 (P1 to P3)? It is the one change here that Ridge waits on.
- Fen: one shared package for the three copied files, or let them differ (P5)?
- The maintainers' instance: on a real run, does Ridge 0.102.0 find the labelled clouds (finding 2)? If it does,
  say how, and P2 is still worth having for the paths.
- Where the golden file lives: a release asset, or a small file in `core/tests/data/` that Ridge copies.

## The maintainers' check (2026-12-20, added after)

Each finding read again in the code (build/0.8.7, after 0.8.7.8) and in Ridge's main branch (0.102.0):

- **1, 3, 8, 9 hold as written.** `run_info.sources` has full paths (`site.py`); stages are judged stale by the done
  markers' times (`scan/run.py`, `stale_inputs`); `.github/` has no workflow.
- **2 holds, with no effect today.** Ridge 0.102.0's `labelled_clouds` still looks for `_points` and `_pcc` clouds,
  but nothing in Ridge calls it yet. The GeoPackage itself is found (tried on files named by our code: our brief of
  261220 for Ridge).
- **6 holds, in size about as said.** Counted again: `pdaltools.py` 144 differing lines, `panel_qt.py` 1,456,
  `progress.py` 4 (the paths and names made alike first).
- **7 is larger now.** `SiteJob` 1,651 lines (`_trees` 460), `RidgePointsDock` 3,021 lines and 143 methods.
- Ridge's matching brief is on Ridge's `build/0.103.0` branch, not yet on its main branch.
