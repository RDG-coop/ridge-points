# Buildings that cross the boundary keep all their points (0.8.9.7)

- **Date**: 2026-12-23
- **Author**: fenjoh, with Claude (the maintainers')
- **Branch**: build/0.8.9.7
- **Ridge Points version it starts from**: 0.8.9.6

## Asked for

Fen, of the buildings review: "The cropping of these often cuts off buildings are the edge too." Asked whether buildings
that cross the boundary should keep all their points: "Keep whole buildings".

## Done

- `site_clouds.py`: `_over_the_line` finds where buildings go on past the line (outline and roof, 60 ft at most);
  `_label_over_the_line` labels each scan's points there. The airborne scan was already read that far; a ground scan is
  read again there only when a building crosses. The clouds take those points in (`pipelines._and_over_the_line`).
- The final ground cloud is cut at the boundary. It never was: the smoothed scan went in whole, and points past the line
  took the class of the nearest point inside.
- The run's report says how many points were kept, of which buildings.

## Decisions

- Past the line, what stands on the building's footprint is kept: building points, and low and medium points, since the
  foot of a wall seen from far off is classed as plants inside the line too. Ground and trees over the roof are not.

## Tested

- `core/tests/test_whole_buildings.py`: a made-up house cut in half by the boundary, with the stand-in and with real PDAL;
  a second run does nothing again.
- Farmhouse with a boundary through the barn, all three clouds; before and after compared by eye.
- 262 core tests and 113 engine tests, docs, private words and lint pass.
- **Not tested**: a Mac or Windows; a building more than 60 ft past the line; ground scans without an airborne scan (no
  building is looked for past the line there, as before).

## Open

Nothing.
