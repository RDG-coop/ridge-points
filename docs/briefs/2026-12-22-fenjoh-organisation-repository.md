# The move to RDG's organisation repository (0.8.9.3)

- **Date**: 2026-12-22
- **Author**: fenjoh, with Claude Code (the maintainers' Claude)
- **Branch**: build/org-move
- **Ridge Points version it starts from**: 0.8.9.2

## Asked for

Fen: "We're moving the repository over to our organizational github repository … We're ok with losing the git
history, but can you copy the ridge project over there for now, as well as all the descriptions, license info, etc.
… when I'm doing work it will be a fork to my personal account and a pull request back to the organizations main
trunk. Also is there any personal or project data left in the current repository? If so please wipe." The personal
repository is to be renamed `ridge-points-archive`.

## Done

1. Looked through every tracked file for private details. The new repository is public: anyone can read it.
   - The private-words check already passed: no real site names.
   - No email addresses (apart from RDG's own in `metadata.txt`) and no point clouds or rasters.
   - **Found:**
     - The made-up test site (`core/tests/sites.py`) sat at the coordinates of a real site, Woodland, to within
       10 ft. The shared results file and a stray roofer log carried them too.
     - The maintainers' workstation's name appeared in docs and code comments, with its username in example paths
       and the name of a private project.
2. Moved the made-up site to a round, made-up place (1,600,000 / 500,000 ft, EPSG:6590). The tests now compute
   their points from it. Remade `core/tests/data/golden_contract6.gpkg` with `tools/make_golden.py`.
3. Removed `core/tests/roofer.log.json`, and `.gitignore` now ignores `roofer.log.json`.
4. Replaced the workstation's name with "the workstation", the private project with plain words, and paths with
   `<you>` or a description: ARCHITECTURE, CHANGELOG, DECISIONS, TESTING, the engine's docs, `splats.py`,
   `report.py`, `config.py`, `compare_splats.py`, `import_scan.py`, `test_run.py`.
5. Pointed the links to `RDG-coop/ridge-points`: `metadata.txt` (repository, tracker) and `NOTICE`. Older briefs and
   the changelog keep the old name, as history.
6. `AGENTS.md`:
   - rule 1: everyone, the maintainers included, works on a fork;
   - rule 3: no real places, even for made-up sites.
7. `docs/MAINTAINING.md`: pull requests into the organisation's `main`; checks run on GitHub; public means looking
   before every push.
8. Version 0.8.9.3, so the organisation's first release carries its own links. The plugin is otherwise unchanged.

## Decisions

- **The new repository starts from one commit, with no history** (Fen's choice). The old history mentions private
  details throughout, so carrying it over would have needed a full rewrite.
- The old repository's history is left as it is: it stays private, renamed and unused. Rewriting it would spoil the
  record it is kept for.

## Tested

- 250 core tests and 108 engine tests pass, and so do the docs check, the private-words check and the lint.
- Searched again for the old coordinates, the workstation's name and computer paths: none left.
- **Not tested**: the plugin in QGIS. Nothing in it changed apart from its version and links.

## Open

- **Ridge's tests keep their own copy of the golden file**, so that copy still sits at the old, real place. Ridge's
  session should copy the new one, above all if Ridge's repository is or becomes public.
- `docs/ARCHITECTURE.md` names Ridge's repository as `fenjoh/ridge`. Change it if Ridge moves too.
