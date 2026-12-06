# usecraft design

**Status:** Package.use file behavior amendment pending review  
**Date:** 2026-12-06

## Goal

Build `usecraft`, a keyboard-driven Gentoo USE settings editor that provides a
more capable alternative to UFED. It must handle global USE settings,
USE_EXPAND values, and package-specific settings in `/etc/portage/package.use/`.
Package discovery must include all packages and versions available from the
configured Portage repositories.

The tool is for editing configuration only. It must not synchronize
repositories, install packages, or run `emerge`.

## Approved decisions

- Working name: `usecraft`.
- UI: Python with Textual.
- Manage both global settings in `/etc/portage/make.conf` and package settings
  under `/etc/portage/package.use/`.
- Search the full configured Portage package catalog and allow choosing a
  package version.
- Show flags declared by the selected ebuild, including USE_EXPAND-derived
  flags; preserve existing flags and allow custom flags.
- Let the user choose whether a setting applies to the selected version or a
  broader package atom.
- Update matching package.use entries in place. If duplicate atoms exist, show
  all locations and conflicts, then let the user choose a row to edit or
  explicitly resolve duplicates.
- If no matching package.use entry exists, append the new atom to the dedicated
  `/etc/portage/package.use/usecraft` fragment; do not create per-package files.
- If `/etc/portage/package.use` is a regular file, edit or append entries in
  that file directly and suggest that the user convert it to a directory of
  fragments by moving the existing file into the new directory.
- Stage edits and require review of a diff before saving.
- Preserve unrelated configuration and comments. Refuse an edit when syntax
  cannot be safely parsed and round-tripped.
- Make backups and atomically replace changed files. Do not self-elevate.
- Create a public GitHub repository at `zeekec/usecraft` after design and
  implementation planning are approved. Track work with a parent issue and
  phase-sized sub-issues derived from the implementation plan.

## Architecture

Keep the application divided into four responsibilities:

1. **Portage data provider** — searches configured repositories, enumerates
   package versions, and supplies declared flag metadata for a selected
   ebuild.
2. **Configuration store** — reads and updates the targeted assignments in
   `make.conf` and matching entries in the `package.use` fragments while
   preserving unrelated content.
3. **Change plan** — holds staged edits, validates them, and produces the
   review diff before any file is written.
4. **Textual UI** — presents global and package workflows, package/version
   search, flag toggles, duplicate resolution, and save confirmation.

The Portage provider is an interface boundary. The exact supported Portage
metadata API and canonical USE_EXPAND representations must be verified against
current Portage behavior before implementation; they are not assumed here.
The UI and config editor must be testable with a fake provider and temporary
configuration trees without requiring a live Portage repository or root access.

## User workflows

### Global settings

The home screen offers a Global settings workflow for USE and USE_EXPAND
assignments in `make.conf`. The editor reads the file as configuration data; it
must never source or execute it. It changes only settings it can safely parse
and round-trip, retaining unrelated assignments, comments, and formatting.

### Package settings

The Package workflow searches all packages and versions available from the
configured repositories. The user selects a package version, then chooses
whether edits apply to that version or to a broader package atom. The flag
picker shows metadata-declared flags and relevant USE_EXPAND values, while
retaining existing or custom flags even if metadata does not declare them.

The app scans the configured `package.use` fragments for matching atoms. It
shows each matching source location and any conflicting values. The user
chooses which entry to edit or explicitly resolves duplicates. Unselected
entries are not silently modified.

If no matching entry exists and `package.use` is a directory, the app stages a
new entry in `/etc/portage/package.use/usecraft`. It creates the directory or
the `usecraft` fragment only after the user confirms the reviewed diff. If
`package.use` is a regular file, the app edits or appends directly in that file
and shows a non-blocking suggestion that the user can convert to a fragment
directory by moving the existing file into the new directory. The app does not
perform that migration.

### Review and save

Edits remain staged until the user reviews a diff and confirms saving. The app
creates a backup before replacing each changed file and uses atomic replacement
for each individual file. It reports permission errors without attempting
privilege escalation. For a multi-file save failure, it reports which files
were written and where backups are available; it must not claim the entire save
succeeded.

## Error handling and safety

- Do not execute shell configuration or invoke `emerge`.
- Fail closed when targeted syntax cannot be parsed without changing unrelated
  content.
- Preserve unknown and custom flag tokens unless the user explicitly changes
  them.
- Show exact file paths and conflicting rows before edits to duplicate atoms.
- When a package has no matching row, show the new `package.use/usecraft` file
  in the diff and create it only after confirmation when `package.use` is a
  directory; when it is a regular file, show the direct file edit and a
  non-blocking directory-migration suggestion.
- Do not modify files until the diff has been reviewed and confirmed.
- Do not sync repositories or make network changes from the application.
- Report stale or unavailable repository metadata rather than silently
  substituting different package/version data.

## Testing

- Unit tests for parsing and round-tripping `make.conf` and package.use
  fixtures, including comments, duplicate atoms, custom flags, and unsupported
  syntax.
- Change-plan tests for diff generation, validation, backups, atomic writes,
  permissions, and partial multi-file failures.
- Portage-provider tests using fake repository metadata for package/version
  search, declared flags, USE_EXPAND data, and version-specific atom selection.
- Textual Pilot tests for keyboard navigation, package/version selection,
  flag toggling, duplicate resolution, diff review, cancellation, and save
  confirmation.
- A read-only integration check against a real Portage installation may be
  added after the provider interface is verified; unit tests must not require
  root.

## GitHub tracking

After the written design and implementation plan have been reviewed, create a
public repository named `usecraft` under `zeekec`. Use GitHub Issues to track
the work: create a parent issue and phase-sized sub-issues based on the
approved implementation plan. Do not create the repository or issues before
those review gates are complete.

## Validation still required before implementation

1. Verify the current Portage mechanism for enumerating configured-repository
   packages, versions, declared flags, and USE_EXPAND metadata.
2. Verify the canonical USE_EXPAND representation and package atom behavior
   for version-specific versus broader package.use entries.
3. Confirm the configuration syntax the editor will support and fail closed on
   unsupported constructs.
