# Agent Instructions

## Project structure

- Keep Portage metadata discovery, config parsing, staged file changes, and
  Textual UI code in separate modules under `src/usecraft/`.
- Reuse the interfaces and data models defined by the implementation plan
  rather than duplicating parsing or Portage behavior in UI screens.

## Tests

- Run the full suite with `python -m unittest discover -s tests -v`.
- Use fake Portage metadata and temporary config roots in tests. Tests must not
  require root, mutate `/etc/portage`, sync repositories, or access the network.
- Write a failing test before production changes and verify the failure is for
  the expected behavior.

## Portage configuration safety

- Treat `make.conf` as data; never source or execute it.
- Preserve unrelated lines, comments, custom flags, and unsupported text.
  Refuse edits when targeted syntax cannot be safely parsed and round-tripped.
- Stage edits and show a diff before saving. Do not write from UI screens.
- The application must not self-elevate, sync repositories, install Gentoo
  packages, or run `emerge`.
- For a regular `package.use` file, edit it directly and suggest a fragment
  directory migration without performing the migration. For a directory, put
  new unmatched entries in its `usecraft` fragment.
