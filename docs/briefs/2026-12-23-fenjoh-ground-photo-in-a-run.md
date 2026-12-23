# The ground photo in every run (0.8.9.9)

- **Date**: 2026-12-23
- **Author**: fenjoh, with Claude (the maintainers')
- **Branch**: build/0.8.9.9
- **Ridge Points version it starts from**: 0.8.9.8

## Asked for

Fen, of the ground photo: "It's amazing! Can you make it a default for a run? Keep in post also jic".

## Done

- A tick box under Step 2, Ground Photo, on by default (`panel.py`), also in projects saved before.
- `RunTask._ground_photo`: the last step of a run, before the photos are cleared. The button in Step 6 › D stays.
- `groundphoto.make(again=False)`: the photo there is kept when nothing it is made from changed (the merge, the adjustments,
  the ground, the buildings), by a mark in the GeoTIFF.
- `overall.py`: it is a step of its own, in the time left too, from how long it took last time.
- `ground_photo.py`: photos missing without the note that they were cleared are taken out of the recording again; a
  corrected scan is found where an earlier version's record doesn't name its folder.

## Decisions

- It never fails a run: what can't be made, or was stopped, is said in the report.
- The layer stays off after a run, as Fen settled for every layer but the clouds.

## Tested

- Made-up data: made at the end of a run, kept when nothing changed, made again when the ground or merge changed, a failure
  that leaves the run standing, the steps and time left, the older record, the missing photos.
- Farmhouse built by an earlier version (four merged recordings, photos cleared), in real QGIS off screen through its task
  manager, finding the ground only: made in 6 minutes, 1 of them taking the photos out of the recordings again; a second run
  kept it (1 s); a run stopped during the photo still completed, with the last photo in place.
- **Not tested**: a Mac, Windows, a full run from the recordings with buildings and trees in one go.

## Open

Nothing new.
