# Status

Where things stand, on one page. Open issues on GitHub are the backlog (labels `bug`, `watch`, `future`,
`needs Fen`). What each version did: `docs/CHANGELOG.md`. Decisions: `docs/DECISIONS.md`.

## Now (0.8.9.9, built 2026-12-23)

0.8.9.9: the ground photo is made at the end of every run, by default. Run in QGIS off screen on Farmhouse; not yet on
Fen's Mac or on Windows.

0.8.9.8: a ground photo, a map picture made from the scanner's own photos (Post Processing › D). Made and looked at on all of
Farmhouse (two recordings), and shown in QGIS off screen; not yet on Fen's Mac or on Windows.

0.8.9.7: buildings that cross the boundary keep all their points, and the final ground cloud is cut at the boundary. Tried
on Farmhouse with a boundary through the barn; not yet on Fen's Mac.

0.8.9.6: trunks that only narrow going up; doubled walls (the path correction levels the walk first, and is judged by
surfaces seen twice); clouds coloured by time of walk; grounds with bilinear resampling. Not yet on Fen's Mac.

0.8.9.5: a DBH layer (trunks as circles at true size), an "Advanced" group for the checking layers, and only the point
clouds on when first loaded. Tried in QGIS off screen on Farmhouse; not yet on Fen's Mac.

0.8.9.4: no longer marked experimental, and offered through RDG's plugin repository (`RDG-coop/RDG-Plugins`). The
plugin works as 0.8.9.2.

0.8.9.3: the repository moved to `RDG-coop/ridge-points` (public, history not carried over), with private details
taken out first. The plugin works as 0.8.9.2.

0.8.9.2: a walk's passes over one place come out as one (path correction on every return; the height correction
keeps returns together). Not tried yet on Fen's Mac.

0.8.9.1: every built scan can be moved in Step 6 › A, not only those the merge left out. Not tried yet on Fen's Mac.


New sites placed in Step 6 › A, transform points picked in the panel, smarter reruns, the Windows fix for files open in
QGIS, and the code in parts: `docs/CHANGELOG.md`. Not tried yet: on Fen's Mac and on Windows; picking with a mouse
(here the clicks were made by a script); QGIS with PDAL's provider opening the plain LAZ files picked on (this
machine's QGIS has none: the test used the same clouds as COPC). Released as v0.8.9.2 on 2026-12-22.

## Next

Still to do from the outside review: the contract as a table both suites test against (P4), once Ridge reads 6.0.
- Trees in two parts (DECISIONS 261219): trunks with DBH and their own confidence; crowns apart, with theirs.
- Fen's answers to trunks round 1, the trunk slice (round 3), trees round 9 and buildings round 5; then second looks for close second trunks
  (`climb.columns`, `second_look`), which found 8 of 30 marked places but would add about 400 at Woodland unchecked.
- The open bugs (issues #6 to #12).

## Open items

- PDAL could not be installed in the development workspace, so the PDAL steps (cleaning, SMRF,
  gridding) are checked on Fen's Mac by the Environment check's self-test; the steps after them are
  tested here with a stand-in (`core/tests/fakepdal.py`).
