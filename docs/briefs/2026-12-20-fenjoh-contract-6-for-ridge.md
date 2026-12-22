# Contract 6.0: what Ridge reads from Ridge Points' next build (for Ridge)

- **Date**: 2026-12-20
- **Author**: fenjoh, with Claude
- **Branch**: build/0.8.7
- **Ridge Points version it starts from**: 0.8.7.8 (6.0 is written from 0.8.8, the next build)

## Asked for

Fen, 261220: approved the outside review's contract work (P1 to P3, in
`docs/briefs/2026-12-20-fenjoh-outside-review-0.8.7.8.md`; Ridge's side is its R2), and new names for the folders
and files: "Can you update the contract and I'll ask Ridge to look for the new ones?"

## Done

`docs/CONTRACT.md`, section "Version 6.0", is the contract. The code that writes it comes in Ridge Points 0.8.8.

## For Ridge

1. **Two-part version.** `run_info.contract_version` = 6 and `contract_minor` = 0. Accept any minor of a major you
   know; ignore layers, fields and roles you don't know. A file with `contract_version` 5 or less is read as now.
2. **Find files through `run_info.outputs`**, a JSON list of `{"role", "path", "bytes", "sha256"}`, `path` relative
   to the GeoPackage's folder, `/` between folders. Roles: `categories`, `ground` (combined: build terrain from it),
   `ground_air`, `ground_change`, `cloud_air`, `cloud_ground` (the one to read), `cloud_ground_all_points`,
   `scan_paths`, `ground_flags`, `ground_weight`. Any may be missing. With this, Ridge needs none of Ridge Points'
   file names for a 6.x run; `labelled_clouds` (which looks for `_points`/`_pcc` clouds) can read the roles
   `cloud_air` and `cloud_ground`.
3. **Finding the GeoPackage itself** (the one name Ridge still needs): `Ridge Points to Ridge_<code>_<YYMMDD>.gpkg` in
   the project folder, the latest date in the name; then the names Ridge knows today, for older runs.
4. **`run_info.sources`** is `[{"role", "name", "path"}]`, the path relative to the project folder or `null`: no full
   paths of the computer that ran it.
5. **Folders**: `Lidar Air Scan_<code>/` and `Lidar Ground Scan_<code>/` (were `Lidar_<code>/`, `Lidar Scan_<code>/`),
   each with its finished files on top and `backend/` for the rest. Don't look into them by name: use the list.
6. Nothing else changes: layers, fields, units, CRS and the clouds' dimensions are as in 5 with what was added since
   (`crowns_outside`, `crown_from`, `settings.area`).

Still to come (P3, P4): one made-up GeoPackage written by Ridge Points' own code, for Ridge's tests to read; then the
contract as a table both suites test against.

## Tested

Nothing yet: this is the contract, ahead of the code.

## Open

- Ridge: say if a role is missing that Ridge needs.
