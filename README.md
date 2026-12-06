# usecraft

[![tests](https://github.com/zeekec/usecraft/actions/workflows/tests.yml/badge.svg)](https://github.com/zeekec/usecraft/actions/workflows/tests.yml)

`usecraft` is a keyboard-driven terminal UI for editing Gentoo USE settings. It
manages global `USE` and USE_EXPAND values in `make.conf` and per-package
settings in `/etc/portage/package.use`, including USE_EXPAND-derived flags.

It edits configuration only. It never synchronizes repositories, installs
packages, or runs `emerge`.

## Requirements

- A Gentoo system with Portage's Python API available
- Python 3.9 or newer
- A terminal supported by Textual

## Installation

From a checkout:

```sh
python -m venv --system-site-packages .venv
. .venv/bin/activate
pip install -e .
```

`--system-site-packages` is required on Gentoo because `portage` is provided by
the system installation and is not a PyPI package.

Then launch:

```sh
usecraft                 # uses /etc/portage
usecraft /path/to/etc/portage
usecraft --help
```

The optional positional argument selects the Portage configuration directory.
It must already exist.

Editing `/etc/portage` normally requires the files to be writable by the account
running `usecraft`. The application does not elevate privileges; if a write is
denied, it reports the error. Run it with appropriate access (for example,
`sudo -E usecraft` from a terminal you control) if you intend to write system
configuration.

## Global settings

Choose **Global settings** on the home screen to edit:

- ordinary `USE` flags
- every USE_EXPAND variable configured by the active Portage profile

The profile supplies the variable names and candidate values. You can also add
a custom value that is not present in repository metadata. Space toggles the
selected table row. **Done** returns with edits staged; **Cancel** discards
edits made since the screen opened.

`make.conf` is treated as data and is never sourced or executed. `usecraft`
supports a deliberately narrow syntax for the variables it edits: a literal
assignment, optionally single- or double-quoted, on one line or spread across
several quoted lines:

```sh
USE="foo -bar"
LINGUAS="en"
USE="first second
     third -fourth"
```

When a multiline assignment is edited, `usecraft` preserves its quote style,
indentation and line structure, and reflows the edited token list across those
lines. Unrelated lines and comments are preserved.

It refuses to edit a target variable when the assignment uses shell expansion,
command substitution, backslash continuations, unbalanced quotes, or appears
more than once.

## Package settings

Choose **Package settings**, search the full configured Portage repository
catalog by `category/package` (or a substring), then select a repository-aware
package version. Search results keep the CPV and repository identity, so two
repositories providing the same CPV remain distinguishable.

For the selected version you can:

- inspect flags declared by that ebuild, including USE_EXPAND flags
- toggle declared flags, or add a custom flag
- choose a **version-specific** atom or a **package-wide** atom before staging
- see every matching `package.use` row, with its file, line, atom, and flags

Matching uses Portage atom semantics. Editing one row changes only that row.
When the same atom appears in several rows, the screen shows each location and
its conflicting values. **Resolve all duplicates** applies only the flags you
toggled to every duplicate row, and only after an explicit confirmation dialog.

`package.use` also supports extended USE_EXPAND syntax:

```text
*/*    LLVM_TARGETS: -* AMDGPU BPF X86 WebAssembly SPIRV
```

A token ending in `:` applies that USE_EXPAND group to the following values
until the next group marker. `-*` resets the group and is shown as a
non-toggleable wildcard row. Group values keep their original case, matching
Portage's lowercase-prefix behavior (for example `llvm_targets_AMDGPU`).
`*/*` matches every package through Portage atom matching.

### package.use layouts

`/etc/portage/package.use` may be either a directory of fragments or a single
regular file:

- **Directory:** a new entry with no matching row is staged in
  `package.use/usecraft`. Existing fragments are edited in place.
- **Regular file:** entries are edited or appended directly in that file. The
  screen suggests converting to a directory by creating `package.use/` and
  moving the file into it; `usecraft` never performs that migration.

If `package.use` does not exist, a new `package.use/usecraft` is staged and the
directory is created only after you confirm the diff.

## Review and saving

Choose **Review changes** to inspect the combined unified diff. Nothing is
written until you press **Save changes** and confirm the dialog. **Cancel and
discard** clears the staged changes without touching files.

For existing files, saving:

1. rechecks that each file still matches the version that was staged
2. refuses symlinked paths or files changed by another process
3. copies the original to a hidden sibling backup named
   `.usecraft-<filename>-YYYYmmddTHHMMSSZ.bak` (a numeric suffix is added on a
   name collision)
4. writes a temporary file in the same directory and atomically replaces the
   original, preserving its mode

Backups are hidden files, and `usecraft` skips hidden and `~`-suffixed files
when reading a `package.use` directory. Portage ignores those names too, so a
backup never becomes active configuration.

If a multi-file save fails partway through, the result screen lists the files
that were written, the backups that were created, and the path-specific errors.
It reports an incomplete save rather than claiming success.

## Safety limits

- Never sources or executes `make.conf`.
- Never self-elevates.
- Never syncs repositories or invokes `emerge`.
- Never silently changes unselected duplicate rows or unknown/custom flags.
- Fails closed on unsupported configuration syntax.

## Development

Run the test suite:

```sh
python -m unittest discover -s tests -v
```

CI runs the same suite inside the rolling `gentoo/stage3:amd64-openrc` container
on pushes, pull requests, a weekly schedule, and manual dispatch. To reproduce
it locally:

```sh
docker run --rm -v "$PWD:/workspace" -w /workspace \
  gentoo/stage3:amd64-openrc /bin/bash -lc '
    python -m venv --system-site-packages /tmp/usecraft-venv
    . /tmp/usecraft-venv/bin/activate
    python -m pip install .
    python -m unittest discover -s tests -v
  '
```

Tests use fake Portage metadata and temporary configuration roots. They do not
require root, network access, or a live Portage tree. The optional system
Portage integration check is read-only and skips when Portage data is not
available.

The implementation plan and design specification live under
`docs/superpowers/`.
