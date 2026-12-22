# Ready for shared development: neutral site names, docs, licence, GitHub

- **Date**: 2026-12-16
- **Author**: fenjoh, with Claude Code (the maintainers' Claude)
- **Branch**: `docs/shared-development` (from `build/0.8.6`)
- **Ridge Points version it starts from**: 0.8.5

## Asked for

Fen, as colleagues join: tidy the GitHub ecosystem the way Ridge's was (Ridge's brief "Preparing a repository for
shared development", given as a recipe): a landing point for other agents, docs brought up to date at every build,
a brief contract, the decision log in its own file, a licence. His answers: **GPL-3.0**; the engine keeps its own
decision log; the contract with Ridge stays here; **site codes swapped for neutral names and the history
rewritten** ("C, swap them and rewrite history"), in place on GitHub ("a"); the maintainers talk to him with the
real names, the repository holds only the neutral ones; build branches `build/<version>`, merged into `main`
automatically at the end of a build; diagnostics in issues with paths shortened; the RDG organisation move and
branch protection later (in his to-do list).

## Done

1. **Neutral site names, history rewritten.** A private table (outside this repository) maps each real code to a
   neutral name; every commit, message, branch and tag rewritten with them (`git filter-branch`), then checked:
   no real code left in any commit. The rewritten `main` and tags v0.7.0 to v0.8.5 force-pushed; a backup bundle
   of the old history kept privately. Two tests compared file lists in a fixed order (the new names sort
   differently): made order-free. Clean zips rebuilt from every rewritten tag (not yet on GitHub).
2. **A check that keeps private words out**: `tools/check_private.py`, with the list in `.git/info/private-names`
   (never committed), run with the tests. (Commit hooks couldn't be installed: the sandbox protects `.git/hooks`.)
3. **Docs, moves only** (one commit): the decision logs into `docs/DECISIONS.md` (newest first), version notes into
   `docs/CHANGELOG.md`, `docs/STATUS.md` one page, `RELEASING.md` into `MAINTAINING.md`, `TESTING-0.8.md` into
   `TESTING.md`, briefs renamed `date-author-topic`; every reference followed.
4. **Docs, new writing** (one commit): `docs/README.md` (road map, glossary), `AGENTS.md` (rules, the contract for
   briefs and pull requests, a map naming every module), `CLAUDE.md` imports it, `docs/MAINTAINING.md` (the build
   cycle), `docs/INSTALLING.md`, the briefs README and template, `CONTRIBUTING.md` (forks, noreply email,
   sign-off), `.github/` pull request and issue templates, `CODEOWNERS`, a Settled list in `DECISIONS.md`.
5. **Licence**: `LICENSE` (GPL-3.0) and `NOTICE` (copyright, attribution, every library used and its licence: all
   permissive or GPL-compatible; no third-party data). The build puts both in the zip.
6. **The docs check**: `tools/check_docs.py`, run by `core/tests/test_docs.py`: one version everywhere, a complete
   map, briefs named as the contract says, no email address in the docs.

## Decisions

- Rewrite in place (Fen), not a fresh repository; what the rewrite can't reach: the four old pull requests on
  GitHub (only GitHub Support can purge them) and the old release zips (clean ones ready to replace them).
- The private-words list stays outside the repository; the check skips where there is no list (contributors).
- The install guide (`INSTALLING.md`) split from the maintainers' guide (`MAINTAINING.md`).

## Tested

- All tests pass (139 core, engine unittest), with the docs check, the private-words check and the lint; the zip
  carries `LICENSE`, `NOTICE` and the field guide, and nothing that isn't the plugin's.
- The rewritten history checked for every real code: none, locally and on GitHub's `main`.
- Not tested: GitHub's own view of the templates (they appear once merged); the docs' brevity pass not done.

## Open

- **Fen**: the RDG organisation move (before inviting colleagues), branch protection (needs a paid plan), the old
  pull requests (#1 to #4) purged by GitHub Support, replacing the old release zips with the clean ones.
- Labels and the backlog as GitHub issues (proposed, waiting for Fen).
- roofer's licence to confirm (it is downloaded at the person's request, not shipped).
- "Copy diagnostics" to shorten paths (for issues).
- `docs/DESIGN.md` overlaps `docs/ARCHITECTURE.md`: a brevity pass.
