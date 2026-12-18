Downloader+ (Custom Resilient Downloader) v2.2.0
Author: GATMEON

Description
-----------
Ultra-resilient HTTP/1.1 download manager for Nexus Mods with pre-MO2 NXM
interception, auto-resume, full metadata indexing, and history sync.

Contents (plugins/downloader_plus/)
-----------------------------------
- __init__.py                MO2 plugin entry point
- custom_download_manager.py Main Downloader+ plugin
- retry_logger.py            Rotating logger helper (writes logs to <MO2>/logs)
- nxm_relay.exe              Compiled Pre-MO2 NXM relay executable
- nxm_relay.cs               Full C# source for nxm_relay.exe
- README.txt                 This file

Installation (Mod Organizer 2)
------------------------------
This is a Mod Organizer 2 Python plugin (do NOT install it as a game mod in
MO2's left-pane Mod List).

Option 1:
  Extract the `plugins` folder from this archive into your Mod Organizer 2
  root directory (the folder containing ModOrganizer.exe), so the plugin lives
  at:
      <MO2>/plugins/downloader_plus/

Option 2:
  Copy the `downloader_plus` folder directly into:
      <MO2>/plugins/downloader_plus/

After copying the files, restart Mod Organizer 2 and open the Downloader+ tab.

Notes
-----
- Uses Mod Organizer 2's configured downloads/mods directories and Nexus Mods
  credentials (API key / OAuth configured inside MO2).
- Plugin configuration (`downloader_settings.ini`) and runtime relay IPC state
  (`.nxm_ipc.txt`) are generated automatically on use.
