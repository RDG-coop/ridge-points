# Maintaining Ridge Points (Fen and his Claude)

Contributors don't need this; it is how the maintainers build, review and release. The rules for everyone are in
`AGENTS.md`.

## How Fen works

- Fen (RDG) is a landscape designer, not a programmer: explain in plain words, show results (pictures, numbers),
  and ask before changing a settled design decision. Disagreement is welcome; unearned confidence isn't.
- He tests on his Mac in QGIS, installing the plugin from a zip; his real sites are private.
- Talk to Fen with the real site names; write only the neutral names into the repository (the maintainers keep the
  private table outside the repository; `tools/check_private.py` refuses a real name, from the maintainers' list in
  `.git/info/private-names`).
- Deletes and GitHub pushes ask Fen; the maintainers' Claude saves deletes for the end of a piece of work, as one
  list (path, size, why each can go), and pushes only when Fen has asked.

## The build cycle

1. **Branch** `build/<version>` from `main` (not `v<version>`: that is the release's tag).
2. **Read the issues and pull requests** on GitHub and report them to Fen in plain language: what each asks, what
   it would change, a recommendation. Act on none without his say.
3. **Check in** before any major change, with options and a recommendation.
4. **Build**: code and tests together; every reported bug gets a test that reproduces it first.
5. **Bump the version** in all four places (`AGENTS.md`, Versions).
6. **The docs checklist**: `docs/STATUS.md` (one page: now, next, open); `docs/CHANGELOG.md` (what this version
   did, newest first); `docs/DECISIONS.md` (each decision, newest first); `docs/ARCHITECTURE.md` and
   `docs/DESIGN.md` where how it works changed; `AGENTS.md`'s map when a module is added or removed;
   `docs/CONTRACT.md` and a brief for Ridge when the files Ridge reads change; `docs/TESTING.md` (what Fen should
   check); `docs/SCANNING-TECHNIQUE.md` when processing taught something about scanning (the rule only,
   no examples; change its Amended date); a brief for the build.
7. **The full test run**: `python tools/test.py` (tests, the docs check, the private-words check, the lint).
8. **Deliver**: the zip (`python tools/build.py`) with a numbered list of what to check, and what was not tested.
9. **Pull request**: push `build/<version>` to Fen's fork and open a pull request into `main` of
   `RDG-coop/ridge-points` (since 2026-12-22 the organisation's repository is the one everyone works from; Fen's own
   account holds his fork). The maintainers' Claude merges its own pull request at the end of the build, once the
   full tests pass (Fen, 2026-12-22: "You merge them"; before the move, 2026-12-16: "automatically merge with main at
   the end of a build"). Contributors' pull requests are Fen's to merge. Fen deletes old branches himself.
10. **Clear the test data** (Disk space, below), before the build is called finished.
11. **Release**: the maintainers' Claude publishes it on `RDG-coop/ridge-points` (tag `v<version>` on `main`, the zip
    attached, plain-language notes) once the build has results (Fen, 2026-12-21: "build all the way thru to the zips
    and release"), unless Fen says otherwise for that build.
    RDG's plugin repository (`RDG-coop/RDG-Plugins`) then offers the release to everyone who uses it, by itself: it
    reads the newest published release every day at 06:00 UTC (sooner: its Actions tab, Run workflow). For that:
    - **Attach the zip from `tools/build.py`, its name unchanged (`ridge_points-*.zip`).** One missing or
      renamed stops the updates of every plugin in that repository until it is put right.
    - **The version inside the zip must be new**: QGIS and Blender compare that, not the tag.
    - A draft is not read. A pre-release is offered as experimental.

## Disk space

Fen, 2026-12-20: "write a rule into your process to keep the disk space cleaner". Test rebuilds had filled the disk to
95 %; 121 GB of them could go, most of it second copies of unpacked photos.

- **Before a test on real scans**: check the free space (`df -h ~`) and estimate what the test will write (a full
  rebuild of Woodland's five recordings writes about 80 GB). Tell Fen first when it will write more than 50 GB or leave
  less than 100 GB free.
- **Build no more than the question needs**: one recording rather than the whole site, when one can answer it.
- **Each test folder gets a `NOTE.md` at its start**: what it is for, what else reads it, and when it can go.
- **When a test ends, offer its data for deletion in that same message**, not at the end of the build: first the unpacked
  photos (`ingest/images`, two thirds of a rebuild), then the rest. Keep the scripts, logs, notes and results.
- **At most one full rebuild of a site is kept.** Offer the older one for deletion once the newer one is checked.
- **At the end of every build**, list what is left in the scratch folder and the datasets' `derived/` folders from that
  build, with sizes, for Fen's OK.
- **Before any delete**: the original recording is there; where a second copy is the reason, the two are compared file by
  file; nothing that is kept links into it or reads it. Never an original, hand-picked points, a survey or review answers.
- Fen approves every delete, and each is its own command. Afterwards, check what was kept and say how much space is free.

## Reviewing a contributor's pull request

- Is there a brief, does it follow the template, and does it say what wasn't tested?
- Do the tests and checks pass (`python tools/test.py` on the branch)? Run real scans where it matters.
- Is anything private in it (names, emails, paths, scans)? Is a settled decision being reopened? Does it change
  the contract?
- Report to Fen in plain language with a recommendation; Fen merges (squash), and the maintainers then record its
  decisions in `docs/DECISIONS.md` and its changes in `docs/CHANGELOG.md`.

## GitHub's limits here

- The repository is public, in RDG's organisation (`RDG-coop/ridge-points`, since 2026-12-22; the earlier personal
  repository is kept, unused, for its history). Everyone, the maintainers included, works on a fork and opens a pull
  request; branch protection on `main` can make "only Fen merges" a setting rather than a team rule.
- GitHub runs the core's tests and the checks on every pull request (`.github/workflows/checks.yml`); the maintainers
  still run the full tests, the engine's included, before every merge.
- Public means anyone can read every file and every commit: the private-words check, and a look for coordinates,
  computer paths and machine names, come before every push.

## Making a release (the steps)

1. The version bumped in all four places; `python tools/test.py` passes.
2. `python tools/build.py` writes `dist/ridge_points-X.Y.Z.zip` (refuses if the versions differ or anything that
   isn't the plugin's would go in; `LICENSE` and `NOTICE` go in with it).
3. `docs/CHANGELOG.md` has the version's section.
4. The pull request merged into `main`; then on GitHub (`RDG-coop/ridge-points`), *Releases › Draft a new release*, tag `vX.Y.Z` on `main`,
   the notes, the zip attached.
