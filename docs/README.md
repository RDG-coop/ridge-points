# Ridge Points: the road map

**What it is.** A QGIS plugin by Regenerative Design Group (RDG) that takes raw lidar (handheld Raven recordings
and airborne scans) and makes located, aligned, coloured and classified point clouds, with the ground, buildings
and trees found in them, as ordinary files that RDG's design system, Ridge, reads (`docs/CONTRACT.md`).

**Who does what.** Fen (RDG) and his Claude are the maintainers: they own `main`, the version, the builds and the
releases. Colleagues and their agents fork, work on a branch, and open a pull request with a brief.

## Read in this order

1. `AGENTS.md` (top of the repository): the rules for everyone, the contract for briefs and pull requests, the
   map of the code, the commands.
2. `docs/STATUS.md`: where things stand, on one page.
3. `docs/ARCHITECTURE.md`: how it works now, and why (§2 the principles, §10 the flags).
4. Open issues on GitHub: the backlog (labels: `bug`, `watch`, `future`, `needs Fen`).
5. Then whatever your task touches (the table below).

## Which document answers which question

| Question | Document |
|---|---|
| How do I install and use it? | `docs/INSTALLING.md` |
| How does it work now, and why? | `docs/ARCHITECTURE.md` (the design); `docs/DESIGN.md` (how ground, buildings and trees are found, in detail) |
| Has an outside tool been tried for this? | `docs/TOOLS-TRIED.md` (what was tried, the results, what was kept; check it before building or adding a tool) |
| What was decided, and is it settled? | `docs/DECISIONS.md` (the Settled list first, then every decision newest first); the engine's: `engine/docs/DECISIONS.md` |
| What did each version do? | `docs/CHANGELOG.md` |
| What files does Ridge read? | `docs/CONTRACT.md` (Ridge depends on it: change it only with Fen) |
| How should scans be made in the field? | `docs/SCANNING-TECHNIQUE.md` (the plugin's Field guide PDF) |
| How is a build tested on a Mac? | `docs/TESTING.md` |
| How does the scan engine work inside? | `engine/README.md`, `engine/docs/` (its decisions, operations, architecture, and its lab notebook `PIPELINE.md`: search it, don't read it whole) |
| What did someone do, and why? | `docs/briefs/` (one brief per piece of work, newest last) |
| How do the maintainers build and review? | `docs/MAINTAINING.md` |
| How do I contribute? | `CONTRIBUTING.md` |
| Licence | `LICENSE` (GPL-3.0) and `NOTICE` |

## Words used in this project

- **Airborne scan**: lidar flown over the site (the state's or USGS 3DEP); the position and height reference.
- **Ground scan, ground-based scan**: a handheld scan walked on the site (Raven); a **recording** is its raw folder.
- **The engine**: the part that builds scans from recordings, places and merges them.
- **Anchor**: the scan the others are merged onto.
- **Placement**: where a scan sits on the map (GPS, the airborne scan, or transform points).
- **Transform points**: a person's S/D point pairs (S picked on the scan, D where it really is).
- **Return, doubled**: where a walk comes back to a place; doubled when the two passes don't line up.
- **Path correction, height correction, shear**: ways of fixing a scan's path or heights (`docs/ARCHITECTURE.md` §5).
- **Lift**: one kind of object found (ground, buildings, trees).
- **Shell**: a building's walls, roof faces and outline.
- **HAG**: height above ground.
- **The contract**: the files Ridge reads, and their versions.
- **Brief**: a short note of one piece of work (`docs/briefs/`).
- **Site names** in docs and tests (Farmhouse, Newbuild, Woodland, Courtyard, Garden, Longwalk, Coastal) are
  neutral names for real test sites; Machu Picchu and Portara are public datasets.
