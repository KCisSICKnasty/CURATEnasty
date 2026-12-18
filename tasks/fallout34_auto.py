import re
import sys
import shutil
import winreg
import argparse
import subprocess
from pathlib import Path
from datetime import datetime

INSTALLER_DIR = Path(r"F:\Claude\Fallout34_Installer_v0.9.102")

REQUIRED_FO3_ESMS = ["Fallout3.esm", "Anchorage.esm", "ThePitt.esm", "BrokenSteel.esm", "PointLookout.esm", "Zeta.esm"]
REQUIRED_FNV_ESMS = [
    "FalloutNV.esm", "DeadMoney.esm", "HonestHearts.esm", "OldWorldBlues.esm", "LonesomeRoad.esm",
    "GunRunnersArsenal.esm", "ClassicPack.esm", "MercenaryPack.esm", "TribalPack.esm", "CaravanPack.esm",
]
F34_MASTER_ORDER = [
    "Fallout34.esm", "FalloutNV34.esm",
    "Fallout34_2.esp", "Fallout34_3.esp", "Fallout34_4.esp",
    "FalloutNV34_2.esp", "FalloutNV34_3.esp", "FalloutNV34_4.esp", "FalloutNV34_5.esp",
]


def log(msg: str, level: str = "INFO") -> None:
    print(f"[{datetime.now().strftime('%H:%M:%S')}] [{level}] {msg}", flush=True)


def get_steam_libraries() -> list[Path]:
    libraries = []
    for hive, subkey in [(winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\WOW6432Node\Valve\Steam"), (winreg.HKEY_CURRENT_USER, r"Software\Valve\Steam")]:
        try:
            with winreg.OpenKey(hive, subkey) as key:
                val, _ = winreg.QueryValueEx(key, "InstallPath")
                if val and Path(val).exists():
                    steam_root = Path(val)
                    libraries.append(steam_root / "steamapps")
                    vdf_path = steam_root / "steamapps" / "libraryfolders.vdf"
                    if vdf_path.exists():
                        for m in re.findall(r'"path"\s+"([^"]+)"', vdf_path.read_text(encoding="utf-8", errors="ignore")):
                            p = Path(m.replace("\\\\", "\\")) / "steamapps"
                            if p.exists() and p not in libraries:
                                libraries.append(p)
                    break
        except OSError:
            continue
    return libraries


def find_game(name: str, subkeys: list[str], steam_names: list[str], gog_names: list[str], esms: list[str]) -> Path | None:
    candidates = []
    for hive in [winreg.HKEY_LOCAL_MACHINE, winreg.HKEY_CURRENT_USER]:
        for sk in subkeys:
            try:
                with winreg.OpenKey(hive, sk) as k:
                    for vn in ["Installed Path", "InstallLocation", "path"]:
                        try:
                            v, _ = winreg.QueryValueEx(k, vn)
                            if v:
                                candidates.append(Path(str(v).strip('"')))
                        except OSError:
                            continue
            except OSError:
                continue

    for lib in get_steam_libraries():
        for sn in steam_names:
            candidates.append(lib / "common" / sn)

    for drive in ["C:", "D:", "E:", "F:", "G:"]:
        for gn in gog_names:
            candidates.extend([Path(f"{drive}\\GOG Games\\{gn}"), Path(f"{drive}\\Games\\{gn}"), Path(f"{drive}\\Epic Games\\{gn}")])

    for c in candidates:
        if (c / "Data").exists() and all((c / "Data" / e).exists() for e in esms):
            log(f"Verified {name}: {c}")
            return c
    return None


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--mo2-root", required=True)
    parser.add_argument("--profile", required=True)
    args = parser.parse_args()

    mo2_root = Path(args.mo2_root)
    profile_dir = mo2_root / "profiles" / args.profile
    staging_root = mo2_root / "_f34_staging"
    staging_data = staging_root / "Data"
    target_mod = mo2_root / "mods" / "[OPT_34_01] Fallout 34 Converted Assets"

    fo3 = find_game("Fallout 3 GOTY", [r"SOFTWARE\WOW6432Node\Bethesda Softworks\Fallout3", r"SOFTWARE\WOW6432Node\GOG.com\Games\1454315831"], ["Fallout 3 goty", "Fallout 3"], ["Fallout 3", "Fallout 3 GOTY"], REQUIRED_FO3_ESMS)
    fnv = find_game("Fallout New Vegas Ultimate", [r"SOFTWARE\WOW6432Node\Bethesda Softworks\FalloutNV", r"SOFTWARE\WOW6432Node\GOG.com\Games\1454587428"], ["Fallout New Vegas"], ["Fallout New Vegas", "Fallout New Vegas Ultimate Edition"], REQUIRED_FNV_ESMS)
    fo4 = find_game("Fallout 4", [r"SOFTWARE\WOW6432Node\Bethesda Softworks\Fallout4", r"SOFTWARE\WOW6432Node\GOG.com\Games\1998527297"], ["Fallout 4"], ["Fallout 4", "Fallout 4 GOTY"], ["Fallout4.esm", "DLCNukaWorld.esm"])

    if not (fo3 and fnv and fo4):
        log("Missing required FO3 GOTY, FNV Ultimate, or FO4 installation.", "ERROR")
        sys.exit(1)

    exes = sorted(INSTALLER_DIR.glob("*.exe"))
    if not exes:
        log(f"No installer executable found in {INSTALLER_DIR}", "ERROR")
        sys.exit(1)
    installer_exe = next((e for e in exes if "fallout34" in e.name.lower()), exes[0])

    if staging_root.exists():
        shutil.rmtree(staging_root)
    staging_data.mkdir(parents=True, exist_ok=True)
    shutil.copy2(fo4 / "Fallout4.exe", staging_root / "Fallout4.exe")

    real_data = fo4 / "Data"
    pre_files = {p.relative_to(real_data) for p in real_data.rglob("*") if p.is_file()}

    log(f"Launching {installer_exe.name} -> target staging {staging_root}")
    subprocess.run([str(installer_exe), f"--fo3={fo3}", f"--fnv={fnv}", f"--fo4={staging_root}", f"--output={staging_data}"], cwd=str(installer_exe.parent))

    post_files = {p.relative_to(real_data) for p in real_data.rglob("*") if p.is_file()}
    for rel in (post_files - pre_files):
        dst = staging_data / rel
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(str(real_data / rel), str(dst))

    (staging_root / "Fallout4.exe").unlink(missing_ok=True)

    if target_mod.exists():
        shutil.rmtree(target_mod)
    target_mod.mkdir(parents=True, exist_ok=True)
    for item in staging_data.iterdir():
        shutil.move(str(item), str(target_mod / item.name))
    shutil.rmtree(staging_root, ignore_errors=True)

    ba2s = sorted([f.name for f in target_mod.glob("*.ba2")])
    if not ba2s:
        log("No Fallout 34 .ba2 archives were generated.", "ERROR")
        sys.exit(1)

    custom_ini = profile_dir / "Fallout4Custom.ini"
    custom_ini.parent.mkdir(parents=True, exist_ok=True)
    if not custom_ini.exists():
        custom_ini.write_text("[Archive]\nbInvalidateOlderFiles=1\nsResourceDataDirsFinal=\n", encoding="utf-8")
    lines = custom_ini.read_text(encoding="utf-8", errors="ignore").splitlines()
    updated = False
    for i, line in enumerate(lines):
        if line.strip().lower().startswith("sresourcearchive2list="):
            existing = [x.strip() for x in line.split("=", 1)[1].split(",") if x.strip() and not x.strip().lower().startswith(("fallout34", "falloutnv34"))]
            lines[i] = "sResourceArchive2List=" + ", ".join(existing + ba2s)
            updated = True
            break
    if not updated:
        lines.extend(["", "[Archive]", "bInvalidateOlderFiles=1", "sResourceDataDirsFinal=", "sResourceArchive2List=" + ", ".join(ba2s)])
    custom_ini.write_text("\n".join(lines) + "\n", encoding="utf-8")

    plugins_txt = profile_dir / "plugins.txt"
    if plugins_txt.exists():
        p_lines = [l for l in plugins_txt.read_text(encoding="utf-8", errors="ignore").splitlines() if l.lstrip("*").strip().lower() not in {x.lower() for x in F34_MASTER_ORDER}]
        ins = next((i for i, l in enumerate(p_lines) if l.lstrip("*").strip().lower() == "unofficial fallout 4 patch.esp"), 0)
        p_lines[ins:ins] = [f"*{p}" for p in F34_MASTER_ORDER if (target_mod / p).exists()]
        plugins_txt.write_text("\n".join(p_lines) + "\n", encoding="utf-8")

    log(f"Successfully staged {len(ba2s)} Fallout 34 archives into {target_mod.name} for '{args.profile}'.")


if __name__ == "__main__":
    main()
