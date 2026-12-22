# Contributing to Ridge Points

Thank you for helping. Read `AGENTS.md` first: the rules, the contract for briefs and pull requests, and the map of
the code. `docs/README.md` is the road map.

1. **Fork** the repository and clone your fork. Don't push to this repository's `main`: only the maintainers merge.
2. **Branch** for each piece of work: `<your-name>/<topic>`.
3. **Commit with GitHub's private noreply email** (GitHub › Settings › Emails › "Keep my email addresses
   private"; then `git config user.email <the noreply address>`), and sign off your commits (`git commit -s`): you
   certify you have the right to contribute the change (the Developer Certificate of Origin).
4. **Test**: `python tools/test.py` must pass. Add a test for any bug you fix, one that fails before the fix.
5. **Write a brief** (`docs/briefs/`, from `_TEMPLATE.md`) and **open a pull request** against `main`; the template
   asks for the summary, the brief, the tests and the documents changed.
6. **Leave to the maintainers**: the version, the builds and releases, and the shared logs (`docs/DECISIONS.md`,
   `docs/CHANGELOG.md`, `docs/STATUS.md`). A change to the files Ridge reads (`docs/CONTRACT.md`) needs Fen first.
7. **Nothing private**: no email addresses, client or site names (use the neutral site names), computer or drive
   paths, real scans or results from them, NTRIP logins. Shorten paths in any diagnostics you paste.

Ridge Points is licensed under the GPL-3.0 (`LICENSE`, `NOTICE`); your contributions are too.
