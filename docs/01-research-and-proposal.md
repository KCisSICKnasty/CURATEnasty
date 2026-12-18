# CURATEnasty: research report and proposal (2026-10-11)

## Suite plugin names (2026-10-11)
The SICKnasty Suite paint/livery plugin is **gloss.esp** (G.L.O.S.S., formerly crest.esp / C.R.E.S.T.). Profile snapshots, detect rules, and gray-out flags should match `gloss.esp` / `fcomic - gloss.esp` / `gloss - fcom.esp`, not crest. Other suite stems: paladin, armada, codex, despair, eagle, fcomic, forge, order, regalia, relic, servo, visor.

## 0. Missing local files
`D:\Claude\CURATEnasty\_sources` was empty. None of the local zips are there yet (Mod Setup Tool 1.0.2 x2, MWSE/Delta/OpenMW/MOMW scripts, Setup Tool 0.0.3, Root Builder 5.1.1, Profile Sync 2.2.0, List Exporter 2.0.0, Curation Club 1.1.0, Mod Backup Utility 0.0.1 + 2.3.0, creation_organizer 1.1.0 + Default/Wabbajack JSONs, Wabbajack 4.2.3.0, Reliquary 1.0.1) and no icon PNG. I worked from the GitHub repos, cloned into `_research\repos`. The Creation Organizer JSONs (Default/Wabbajack) aren't on GitHub, so I still need those from you.

## 1. What each tool does, and where it keeps state

| Tool | What it does | State / config |
|---|---|---|
| **Wabbajack 4.2.3** | Installs a compiled list. On an update it deletes every file in the install folder that isn't in the list, **except** `downloads`, `profiles\*\saves`, and any path with a `[NoDelete]` folder/name in it (`FileDeletionRules.cs`). It overwrites `ModOrganizer.ini` and every profile file (`modlist.txt`, `plugins.txt`, `loadorder.txt`). It has **no post-install hook**: it only opens readme/website links. | `.compiler_settings`: `Profile`, `AdditionalProfiles`, `AlwaysEnabled`, `NoMatchInclude`, `Ignore`. A compile includes mods that are enabled in the compiled profiles (or `AlwaysEnabled`). |
| **Mod Setup Tool** (Post-Setup Tool, site/1003) | C#/WPF exe next to ModOrganizer.exe. Reads `setup_steps.json` (an array of steps, each with markdown content, `SwitchStep` yes/no, `Skippable`, and `Actions`/`YesActions`/`NoActions` of type RunAsAdmin, RunApplication, MoveToStep, CopyFiles, MoveFiles, DeleteFiles). An optional `Plugins\ModSetup.py` MO2 plugin launches ModSetup.exe and **kills MO2 with `taskkill /f`** until setup is done. | Marker files `.setup_in_progress.txt` / `.setup_complete.txt` in the MO2 root, plus MO2 plugin setting `ModSetupTool/setupcomplete`. That setting lives in ModOrganizer.ini, so a WJ update resets it. |
| **Root Builder** | Deploys `mods\<mod>\Root\` files into the game folder (copy / link / usvfs), with autobuild on launch and clear on exit. | `plugins\data\RootBuilder\<game path>\<game version>\BuildData.json` (exists while a build is deployed), `GameData.json` cache, `Backup\`; settings in ModOrganizer.ini (`RootBuilder/*`). Your list ships with Root Builder, and its game path is the real Steam folder (no Stock Game). |
| **Profile Sync** | Keeps mod order identical across the profiles in a sync group. State groups sync enabled/disabled state per category. | `plugins\data\ProfileSync\<instance>\SyncGroups.json`, plus `<group>\<group>.txt` and `<group>_<state>.txt` modlists. |
| **List Exporter** | Exports the modlist to HTML/MD/CSV/JSON; excludes mods by tag. | Settings only. Nothing to conflict with. |
| **Curation Club** | Moves CC files from `Data\` into one MO2 mod per creation, with undo. Root Builder support moves the manifests too. | `<MO2>\CurationClub\curation_state.json` (source and destination of every move), `creations_database.json`. **The bundled database is Skyrim-only (77 entries); there are no FO4 entries.** |
| **Mod Backup Utility** | Standalone exe. Scans a vanilla game into `GAMEGUID_Config.json` (+ optional `_Game.zip`), then backs up changed/new files into `GAMEGUID_BACKUPGUID_Backup.json/.zip`. Not MO2-aware. | `Backups\` next to ModBackup.exe. |
| **MO2 Setup Tool** (site/599) | Installs MO2 plus Kezyma's plugins, can make a Stock Game, writes `.meta` files for WJ. | None at runtime. |
| **Creation Organizer 1.1.0** (weds4) | MO2 tool plugin. Reads a JSON mapping CC plugin base name to `{move_to, enable_cc, others_to_enable}`, creates the mods, then moves (same drive) or copies the CC files into them. | `plugins\creation_organizer\creation_organizer.json`. No undo record. |
| **Reliquary 1.0.1** (GPL-3.0) | Java (bundled runtime) Steam depot downloader. Downloads or switches a game to a catalogued build and identifies the build by hashing the exe. **No backup, no rollback**; needs a Steam login. CLI: `login / logout / status / list / download <appid> <version> <dest>`. | Token under the user's profile; `catalog.edn` lists FO4 1.11.240 (public), build 22848228, 1.10.984, 1.10.163. **The 1.10.163 exe hash in the catalog looks like a placeholder** (`7c8d9e0f1a2b…`), so don't trust it. |

## 2. Creation Organizer bugs to fix (source + Nexus posts)
1. Skyrim SE only (hard game check and registry path).
2. JSON path is relative to the working directory (`.\plugins\…`), so it fails when MO2 is started from a shortcut or a launcher (3 separate reports).
3. `Path.rename` fails across drives (game and MO2 on different drives), and the copy fallback leaves duplicates that the game still loads (reports from Jul 2024, Mar 2025, Aug 2022).
4. Linux path case (`data` vs `Data`): PR #2 is open upstream.
5. Only looks for `.esm/.esl/.bsa`. FO4 needs `.ba2` with ` - Main.ba2` / ` - Textures.ba2` suffixes; `with_suffix` can't produce those.
6. `onRefreshed` gets reconnected on every run, so callbacks stack up.
7. Reads the registry path with no separator (`"{path}data"`).
8. No undo, no log, no dry run; the plugin version says 0.0.6 while the release is 1.1.0.
9. Users get "thank you for purchasing AE, please install your content" after moving CC out of Data (Nov 2023 report). The game/Steam notices missing AE content.
10. Instructions are confusing (many posts).

## 3. FO4 Anniversary Edition facts that matter
- Your Steam `Data\` has 519 cc* files (166 esl, 7 esm, 346 ba2). `Fallout4.ccc` lists 173 plugins. The game auto-loads anything in `Fallout4.ccc` that's present in Data, and MO2 locks those at the top.
- AE Creations downloaded from the in-game menu **while running through MO2 land in `overwrite\`**, not in Data (source: Creations Picker, fallout4/mods/98174). Detection has to scan Data + overwrite + mods.
- Your compiler instance uses the real Steam folder, which has the full AE set, plus CC Packer outputs (`CCPacked_*.esl`) and a "The SICKnasty Suite - Creation Club Dummies" mod. The base vs AE split has to account for both (questions below).

## 4. What we may reuse (license check)
| Source | Verdict |
|---|---|
| Creation Organizer (Nexus box: modify/convert/assets OK with credit, no selling; repo has no LICENSE) | **Reuse allowed with credit to weds4.** It's ~270 lines and I'd rewrite most of it anyway, but credit stays in the README. |
| All Kezyma tools (Nexus box: ask before modifying or using assets; repos have no LICENSE) | **No code reuse.** We study the design and write our own code. Reading and writing their *state files* for interop (Root Builder BuildData.json, Profile Sync SyncGroups.json, Curation Club curation_state.json, setup_steps.json format) is compatibility, not copying. If you want deeper reuse, PM Kezyma. |
| Wabbajack (GPL-3.0) | Reading its DTO/rules to match behavior is fine. Copying code would make CURATEnasty GPL-3.0. I won't copy any. |
| Reliquary (GPL-3.0) | Same: call its exe/CLI as an external program. No code copying, so no GPL obligation. |

## 5. Conflicts with the plan
1. **"Install/uninstall mods" after Wabbajack:** WJ only installs what's in the compile. Variant-only mods have to ship in the compile (I'd recommend shipping them disabled through an extra compiled profile). "Install" then means enable/move into place, and "uninstall" means disable or stash. CURATEnasty can't download anything without becoming a second Wabbajack.
2. **CC files moved into MO2 mods get deleted by the next WJ update** unless the mod path contains `[NoDelete]`. So CURATEnasty's CC mods must be named `[NoDelete] …`, or kept in a `[NoDelete]` stash and rebuilt after every update.
3. **WJ update wipes profile files and ModOrganizer.ini.** That's good for update detection: CURATEnasty's state file lives in `CURATEnasty\[NoDelete]\` and survives, so we know it's an update and which variants to re-apply.
4. **Root Builder + moving CC out of the Steam Data folder:** both touch the real game folder. CURATEnasty must refuse to run while `BuildData.json` exists (a build is active) and tell the user to Clear first.
5. **Curation Club vs CURATEnasty:** both move CC files. CURATEnasty will read `curation_state.json`. If Curation Club already curated a file, we leave it and just enable/disable its mod. We never move a file Curation Club tracks.
6. **Mod Backup Utility isn't MO2-aware and is all rights reserved.** "Backing up in its format" would mean writing its JSON/zip layout. That's allowed as interop, but it's game-folder oriented and adds little. I'd use our own backup (profile files + moved files manifest) and only *detect* ModBackup to suggest a vanilla backup.
7. **Kezyma's Mod Setup Tool plugin kills MO2 with taskkill.** If both are in a list, the two hooks fight over who runs first. CURATEnasty should detect `ModSetup.exe` + `setup_steps.json` and either insert itself as step 0 or run first and then hand off.

## 6. Hook-point options (WJ has no hook; confirmed in source)
- **A. MO2 plugin gate:** a small Python plugin (MO2 ships Python) that, on the first MO2 launch after an install/update, runs CURATEnasty.exe and closes MO2 cleanly. MO2 reopens when setup finishes. It's guaranteed to run first with no reading required.
- **B. Mod Setup Tool step:** CURATEnasty is step 0 (`RunApplication`, Wait) in `setup_steps.json`. This only works for lists that already ship Kezyma's tool.
- **C. Exe in the list root:** "Run CURATEnasty.exe first." It relies on users reading.
- **D. (recommended) A + B + C together:** the plugin gate is primary; if the list uses Mod Setup Tool, CURATEnasty runs first and then launches ModSetup.exe; the exe can always be run manually.

## 7. Architecture proposal
- **Core + CLI + GUI in C# (.NET 9), Windows.** It's one engine library (`CURATEnasty.Core`) with a CLI (`curatenasty.exe`, for curators and automation) and a WPF GUI (`CURATEnasty.exe`, for users) styled after the Mod Setup Tool. There's also a tiny MO2 Python plugin for hook A. C# fits the WJ/Kezyma ecosystem and gives a native exe with an icon. Python would mean PyInstaller exes, which get antivirus false positives.
- **Packaging (your call):** self-contained single-file (~70-90 MB, nothing for the user to install) vs framework-dependent (~2 MB, needs the .NET 9 Desktop Runtime installed, which is a new requirement).
- **Manifest:** `CURATEnasty\curatenasty.json` (JSON, schema-versioned), modeled on setup_steps.json:
  - `list`: name, version, game, base profile.
  - `questions[]`: id, text (markdown), type yesno/choice, `detect` (e.g. `creations:ae`), `showIf`.
  - `variants[]`: id, `when` (answers), `actions[]` of type `enableMods`/`disableMods`, `stashMods`/`unstashMods`, `addPlugins`/`removePlugins`, `loadOrder` (replace file or diff), `ini` (file/section/key/value), `copyFiles`/`moveFiles`/`deleteFiles`, `organizeCreations`, `mcmPreset`, `message`/`link`.
  - `postSetup[]`: Mod Setup Tool-style steps.
- **State (survives WJ updates):** `CURATEnasty\[NoDelete]\state.json` holds list version, chosen answers, applied variant hashes, a moved-files ledger, and backup ids. Backups go in `CURATEnasty\[NoDelete]\backups\<timestamp>\`. Logs go in `CURATEnasty\[NoDelete]\logs\`.
- **Apply engine:** plan → dry-run diff → backup → apply → verify → record. Every action is reversible from the ledger (rollback = undo the last apply). It keeps `plugins.txt` consistent with `loadorder.txt` and checks MO2 isn't running.
- **AE update flow:** detect update (state version ≠ manifest version) → `[NoDelete]` reminder, wait for confirm → back up → re-organize CC (WJ deleted nothing in `[NoDelete]` mods) → re-apply the chosen variants as diffs against the new base → verify.
- **Interop:** refuse while a Root Builder build is active; honor Curation Club's ledger; after changing a profile, update Profile Sync's group modlist (or warn when the profile is in a sync group); run Mod Setup Tool after us.
- **Tests:** an xUnit test suite with a generated fake MO2 instance (mods, profiles, the 3 txt files, ModOrganizer.ini, fake game Data with dummy cc* files, fake Root Builder/Profile Sync/Curation Club state). Nothing touches your real instances.

## 8. v1 feature candidates (you pick)
1. Part 1 AE flow (2 questions + detection + apply + update + no-AE message) **(core)**
2. Creation Organizer merged in (FO4 + all games, all bugs above fixed, `[NoDelete]` CC mods, undo)
3. Curator authoring mode (diff two MO2 profiles into a manifest + validate)
4. Compile helper (checks `.compiler_settings`: variant mods/profiles included, missing files)
5. Generic questions/variants for any WJ game
6. Game checks (exe hash version, clean install, missing DLC, stray loose files)
7. Post-setup steps (Mod Setup Tool-style, INI/resolution)
8. Rollback
9. Logs + support bundle zip
10. Reliquary integration (optional: detect a wrong version and offer to open Reliquary)
