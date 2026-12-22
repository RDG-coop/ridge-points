# Ridge Points in RDG's plugin repository: release rules, stable label

- **Date**: 2026-12-22
- **Author**: fenjoh, with Claude Code
- **Branch**: feature/plugin-repository
- **Ridge Points version it starts from**: 0.8.9.3

## Asked for

Fen, after Ridge and Ridge Points were added to RDG's plugin repository (`RDG-coop/RDG-Plugins`) and installed from
it in QGIS and Blender: "Is there anything the Ridge and Ridge Points agents need to do to be involved in this?" The
release rules, the stable label and the install steps were proposed, and he asked for a pull request in each
repository. He had said both can be listed as stable.

## Done

- `docs/MAINTAINING.md`, step 11 (Release): what RDG-Plugins needs from a release.
- `qgis/ridge_points/metadata.txt`: `experimental=False`. The version is untouched.
- `docs/INSTALLING.md`: install and update from RDG-Plugins; the zip is the other way.

## Decisions

RDG-Plugins needs nothing from a build itself. It reads the newest published release every day, so what matters is how
a release is published; that is now written where a release is described. Proposed for `docs/DECISIONS.md`: Ridge Points is no longer marked experimental (Fen, 2026-12-22: "Both can
be stable"), and releases reach people through RDG-Plugins.

## Tested

`tools/check_docs.py` and `tools/check_private.py` pass; `core/tests/test_docs.py` and `test_qgis_plugin.py`: 30
passed; `ruff check` clean. The zip built with `tools/build.py` and put through RDG-Plugins' own packaging code: listed
with its icon, not experimental.

**Not tested**: the full `tools/test.py` run (no code changed, so no test was added); QGIS's own window.

## Open

The label reaches people with the next release.
