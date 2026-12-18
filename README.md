# CURATEnasty

CURATEnasty adds a curator-authored setup step to a Wabbajack list. It can ask setup questions, choose a prepared MO2 profile snapshot, preserve curator/user additions marked `[NoDelete]`, apply guarded file and INI actions, record a recoverable transaction, and run optional post-setup instructions. It includes a WPF application, CLI, and optional MO2 startup gate.

## Release status

Version 0.1.0 is a self-contained Windows x64 release targeting .NET 10. It has been exercised against synthetic MO2 instances only. It has not been run against KC's live list, Fallout 4 installation, compiler, or Mod Organizer instance. The local `_sources` folder did not contain the promised Mod Setup Tool, creation organizer resources, Wabbajack sample manifest, or icon; therefore this release uses original implementation and the default executable icon.

## Build and run

Copy the contents of the archive's `MO2-root` folder into the MO2 instance root. The `Source` folder is for curators/developers and should not be copied into the instance. The GUI and CLI are self-contained and do not require a separately installed .NET runtime. The MO2 gate is optional; enable “CURATEnasty Gate” in MO2's plugin settings. The gate requires `CURATEnasty.exe` and `CURATEnasty/curatenasty.json` at the MO2 instance root. To build from source, open `Source/CURATEnasty.slnx` in Visual Studio with the .NET 10 SDK and Windows Desktop workload.

At first launch the GUI asks for the MO2 instance if no instance path was supplied. To run manually, start `CURATEnasty.exe` in the MO2 root. The CLI supports `validate`, `detect`, `author-diff`, `compile-check`, `inspect-game`, `support-bundle`, `apply`, and `rollback`; run it without arguments for usage.

## Curator configuration

Create `CURATEnasty/curatenasty.json` in the MO2 root using the model in `src/CURATEnasty.Core/Models/Manifest.cs` as the schema reference. Use the CLI `validate` command before distribution. A variant must include the complete `modlist.txt`, `plugins.txt`, and `loadorder.txt` lines for its target profile. Set `baseProfile` to the profile the list expects before setup. Configure answers and conditional variants to be unambiguous. Review every file move, INI edit, and delete action against a fake instance first. The validator blocks path traversal and rejects move destinations that are not protected by `[NoDelete]`.

For variant-only mods, provide a separate compiled MO2 profile and add it to the Wabbajack compiler's `AdditionalProfiles`. `author-diff` records a profile snapshot into the manifest; `compile-check` checks that the compiler configuration includes it. Keep game checks and post-setup steps specific and actionable. The optional Mod Backup Utility bridge only writes compatible metadata/archives when the utility and a matching scanned game configuration are already present.

## Modlist changelog and GitHub

Curators can keep a changelog of the list itself. `changelog-baseline <mo2-instance> <profile> [version]` snapshots the profile's mods (with `meta.ini` version, Nexus ID and installation file), plugins and load order. After updating the list, `changelog-record <mo2-instance> <profile> <version> [notes.md]` compares against the last snapshot and adds a dated section to `CURATEnasty/[NoDelete]/changelog/CHANGELOG.md`, listing added, updated (old → new version), removed, enabled and disabled mods, plus added and removed plugins and the smallest set of load order moves. Separators are ignored. A version can only be recorded once; previous snapshots are kept under `changelog/history`.

`changelog-publish <mo2-instance> <owner/repo> <version> [branch] [--release]` pushes `CHANGELOG.md` to the repository through the GitHub REST API (branch defaults to `main`) and, with `--release`, creates a GitHub release for that version using its changelog section as the notes. The token is read only from `CURATENASTY_GITHUB_TOKEN` or `GITHUB_TOKEN` and is never written to disk; it needs contents write access to the repository. Publishing an unchanged changelog skips the commit.

## Safety and data

CURATEnasty refuses profile changes while MO2 is running and refuses game-file changes while Root Builder `BuildData` exists or Curation Club tracks the affected path. It records pre-change backups and transaction metadata under the instance's `CURATEnasty/[NoDelete]` folder. Rollback checks for conflicting changes before restoring files. Keep the generated backup folder until the result is verified. Support bundles should be reviewed before sharing because they contain local configuration and diagnostic information.

The startup gate runs before MO2 proceeds and launches the setup app, then resumes Mod Setup when its handoff files are present or MO2 otherwise. Users can disable the gate from its MO2 plugin settings and run the app manually. The gate source is in `src/mo2-plugin/curatenasty`.

## Credits and permissions

The implementation is original and does not reuse Kezyma Mod Backup Utility or other third-party code. The optional bridge interoperates with the installed utility's data format. Creation Organizer concepts were informed by weds4's published project and permission terms; no Creation Organizer code or assets are included. This project does not bundle third-party assets or executables.

## Limitations for this release

- No live MO2/Wabbajack/Mod Setup handoff run has been performed.
- The MO2 plugin requires the `mobase` Python API and a supported PyQt binding supplied by MO2.
- A curator must author a real manifest and profile snapshots; the repository intentionally does not ship a template that could be mistaken for a ready-to-install list.
- No icon or third-party source archives were available in the project's `_sources` folder.

## Repository, CI & License

- See [ECOSYSTEM.md](ECOSYSTEM.md) for cross-links to related `KCisSICKnasty` repositories and customized forks.
- Automated Python/JSON syntax checks run via `.github/workflows/ci.yml`.
- Third-party research clones (`_research/`, `mods/`, `_sources/`), build outputs, and binaries are excluded via `.gitignore`.
- Licensed under the [MIT License](LICENSE).
