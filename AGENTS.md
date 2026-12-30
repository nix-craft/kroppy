# Notes for working on kroppy

## Changelog

Every change updates `CHANGELOG.md`: add a user-facing entry under today's date
(`## YYYY-MM-DD`, `- **Feature:**` or `- **Fix:**`), in the same commit as the change.

Every build still shows what is missing from `CHANGELOG.md`. Help → View Changelog
lists the hand-written entries, then any commits made after the last commit that
touched `CHANGELOG.md`, grouped by date and without `[skip ci]`. In a source
checkout, uncommitted changes are described at the top (files and line counts,
plus a description from `KROPPY_CHANGELOG_NOTES` or `CHANGELOG.local.md`).
Packaged builds bundle the combined file written by
`packaging/build_changelog.py` (`krop/CHANGELOG.generated.md`) and as `krop/_changelog_build.py`,
which PyInstaller bundles with the krop package. `setup.py` writes both during
`build_py` and editable installs.
