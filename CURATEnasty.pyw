import re
import sys
import json
import ctypes
import shutil
import winreg
import argparse
import threading
import subprocess
import configparser
import tkinter as tk
from tkinter import ttk, messagebox
from pathlib import Path

FREE_AE_PREFIXES = (
    "ccbgsfo4044-hellfirepowerarmor",
    "ccbgsfo4046-tescan",
    "ccbgsfo4096-as_enclave",
    "ccbgsfo4115-x02",
    "ccbgsfo4116-heavyflamer",
    "ccfsvfo4007-halloween",
    "ccotmfo4001-remnants",
    "ccsbjfo4003-grenade",
)

PENTHOUSE_PREFIXES = (
    "bgs_varmintrifle",
    "kinggathcreations_fev",
    "ptrfo4001_t60pistol",
    "ptrfo4002_vangraff",
    "vchgs001fo4_ncrbeasthunter",
)


def detect_fo4_root() -> Path | None:
    try:
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\WOW6432Node\Bethesda Softworks\Fallout4") as k:
            val, _ = winreg.QueryValueEx(k, "Installed Path")
            if val and Path(val).exists():
                return Path(val)
    except OSError:
        pass

    try:
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\WOW6432Node\Valve\Steam") as k:
            steam_root = Path(winreg.QueryValueEx(k, "InstallPath")[0])
        vdf = steam_root / "steamapps" / "libraryfolders.vdf"
        libs = [steam_root / "steamapps"]
        if vdf.exists():
            for m in re.findall(r'"path"\s+"([^"]+)"', vdf.read_text(encoding="utf-8", errors="ignore")):
                libs.append(Path(m.replace("\\\\", "\\")) / "steamapps")
        for lib in libs:
            cand = lib / "common" / "Fallout 4"
            if (cand / "Fallout4.exe").exists():
                return cand
    except OSError:
        pass
    return None


class CURATEnastyWizard(tk.Tk):
    def __init__(self, mo2_root: Path):
        super().__init__()
        self.mo2_root = mo2_root
        self.curate_dir = Path(sys.executable).resolve().parent if getattr(sys, "frozen", False) else Path(__file__).resolve().parent
        self.config_data = json.loads((self.curate_dir / "curatenasty_config.json").read_text(encoding="utf-8"))
        self.fo4_root = detect_fo4_root()
        self.active_profile = "The SICKnasty Suite"

        self.steps = self.config_data["steps"]
        self.current_step_idx = 0
        self.selections: dict[str, str] = {}
        self.skipped_steps: set[str] = set()

        self.title(self.config_data.get("title", "CURATEnasty Setup Wizard"))
        self.geometry("780x590")
        self.resizable(False, False)
        self.configure(bg="#18181b")

        self._build_styles()
        self._build_ui()
        self._render_step()

    def _build_styles(self):
        style = ttk.Style(self)
        style.theme_use("clam")
        style.configure("TFrame", background="#18181b")
        style.configure("Card.TFrame", background="#27272a", relief="flat")
        style.configure("Title.TLabel", background="#18181b", foreground="#f4f4f5", font=("Segoe UI", 15, "bold"))
        style.configure("Sub.TLabel", background="#18181b", foreground="#a1a1aa", font=("Segoe UI", 9))
        style.configure("StepTitle.TLabel", background="#27272a", foreground="#fafafa", font=("Segoe UI", 12, "bold"))
        style.configure("StepDesc.TLabel", background="#27272a", foreground="#d4d4d8", font=("Segoe UI", 9))
        style.configure("Opt.TRadiobutton", background="#27272a", foreground="#f4f4f5", font=("Segoe UI", 10, "bold"))
        style.configure("OptDetail.TLabel", background="#27272a", foreground="#a1a1aa", font=("Segoe UI", 8))
        style.configure("Accent.TButton", background="#dc2626", foreground="#ffffff", font=("Segoe UI", 9, "bold"), padding=6)
        style.map("Accent.TButton", background=[("active", "#b91c1c")])
        style.configure("Sec.TButton", background="#3f3f46", foreground="#f4f4f5", font=("Segoe UI", 9), padding=6)

    def _build_ui(self):
        header = ttk.Frame(self, padding=(20, 16, 20, 8))
        header.pack(fill="x")
        ttk.Label(header, text=self.config_data["title"], style="Title.TLabel").pack(anchor="w")
        ttk.Label(header, text=self.config_data["subtitle"], style="Sub.TLabel").pack(anchor="w", pady=(2, 0))

        self.card = ttk.Frame(self, style="Card.TFrame", padding=20)
        self.card.pack(fill="both", expand=True, padx=20, pady=8)

        self.step_title_lbl = ttk.Label(self.card, text="", style="StepTitle.TLabel")
        self.step_title_lbl.pack(anchor="w")

        self.step_desc_lbl = ttk.Label(self.card, text="", style="StepDesc.TLabel", wraplength=700)
        self.step_desc_lbl.pack(anchor="w", pady=(4, 12))

        self.options_container = ttk.Frame(self.card, style="Card.TFrame")
        self.options_container.pack(fill="both", expand=True)

        self.log_box = tk.Text(
            self.card,
            bg="#09090b",
            fg="#e4e4e7",
            font=("Consolas", 9),
            relief="flat",
            state="disabled",
            height=16,
        )

        footer = ttk.Frame(self, padding=(20, 8, 20, 16))
        footer.pack(fill="x")

        self.progress_lbl = ttk.Label(footer, text="", style="Sub.TLabel")
        self.progress_lbl.pack(side="left")

        self.next_btn = ttk.Button(footer, text="Next >", style="Accent.TButton", command=self._on_next)
        self.next_btn.pack(side="right", padx=(6, 0))

        self.skip_btn = ttk.Button(footer, text="Skip Step", style="Sec.TButton", command=self._on_skip)
        self.skip_btn.pack(side="right", padx=(6, 0))

        self.back_btn = ttk.Button(footer, text="< Back", style="Sec.TButton", command=self._on_back)
        self.back_btn.pack(side="right")

    def _render_step(self):
        for w in self.options_container.winfo_children():
            w.destroy()

        step = self.steps[self.current_step_idx]
        self.step_title_lbl.config(text=step["title"])
        self.step_desc_lbl.config(text=step["description"])
        self.progress_lbl.config(text=f"Step {self.current_step_idx + 1} of {len(self.steps)}")

        default_opt = self.selections.get(step["id"], step["options"][0]["id"])
        self.choice_var = tk.StringVar(value=default_opt)

        for opt in step["options"]:
            rb = ttk.Radiobutton(
                self.options_container,
                text=opt["label"],
                value=opt["id"],
                variable=self.choice_var,
                style="Opt.TRadiobutton",
            )
            rb.pack(anchor="w", pady=(5, 0))
            if opt.get("detail"):
                ttk.Label(
                    self.options_container,
                    text=opt["detail"],
                    style="OptDetail.TLabel",
                    wraplength=670,
                ).pack(anchor="w", padx=(24, 0), pady=(0, 3))

        self.back_btn.config(state="normal" if self.current_step_idx > 0 else "disabled")
        self.skip_btn.config(state="normal" if step.get("allow_skip", False) else "disabled")
        is_last = self.current_step_idx == len(self.steps) - 1
        self.next_btn.config(text="Install & Configure" if is_last else "Next >")

    def _on_back(self):
        if self.current_step_idx > 0:
            self.current_step_idx -= 1
            self._render_step()

    def _on_skip(self):
        step = self.steps[self.current_step_idx]
        self.skipped_steps.add(step["id"])
        self._advance()

    def _on_next(self):
        step = self.steps[self.current_step_idx]
        self.skipped_steps.discard(step["id"])
        self.selections[step["id"]] = self.choice_var.get()
        self._advance()

    def _advance(self):
        if self.current_step_idx < len(self.steps) - 1:
            self.current_step_idx += 1
            self._render_step()
        else:
            self._begin_execution()

    def _log(self, text: str):
        def append():
            self.log_box.config(state="normal")
            self.log_box.insert("end", text + "\n")
            self.log_box.see("end")
            self.log_box.config(state="disabled")
        self.after(0, append)

    def _resolve_tokens(self, raw: str) -> str:
        profile_dir = self.mo2_root / "profiles" / self.active_profile
        return (
            raw.replace("{MO2_ROOT}", str(self.mo2_root))
            .replace("{FO4_ROOT}", str(self.fo4_root or ""))
            .replace("{PROFILE_DIR}", str(profile_dir))
        )

    def _begin_execution(self):
        self.options_container.pack_forget()
        self.step_title_lbl.config(text="Applying Your CURATEnasty Configuration...")
        self.step_desc_lbl.config(text="Please wait while CURATEnasty configures your profile and stages your selected assets.")
        self.log_box.pack(fill="both", expand=True)
        self.back_btn.config(state="disabled")
        self.skip_btn.config(state="disabled")
        self.next_btn.config(state="disabled")

        threading.Thread(target=self._run_tasks_worker, daemon=True).start()

    def _run_tasks_worker(self):
        try:
            for step in self.steps:
                if step["id"] in self.skipped_steps:
                    self._log(f"[SKIP] {step['title']}")
                    continue

                chosen_id = self.selections.get(step["id"])
                chosen_opt = next(o for o in step["options"] if o["id"] == chosen_id)
                self._log(f"\n>>> {step['title']} -> {chosen_opt['label']}")

                for task in chosen_opt.get("tasks", []):
                    self._execute_task(task)

            (self.curate_dir / ".setup_complete").write_text("completed\n", encoding="utf-8")
            self._log("\n[DONE] All post-setup tasks completed successfully!")
            self.after(0, lambda: self.next_btn.config(text="Finish & Launch MO2", state="normal", command=self.destroy))
        except Exception as exc:
            self._log(f"\n[ERROR] {exc}")
            self.after(0, lambda: messagebox.showerror("CURATEnasty Error", str(exc)))

    def _execute_task(self, task: dict):
        action = task["action"]

        if action == "set_mo2_profile":
            self.active_profile = task["profile"]
            mo2_ini = self.mo2_root / "ModOrganizer.ini"
            if mo2_ini.exists():
                text = mo2_ini.read_text(encoding="utf-8", errors="ignore")
                if "selected_profile=" in text:
                    text = re.sub(r"selected_profile=.*", f"selected_profile=@ByteArray({self.active_profile})", text)
                else:
                    text = text.replace("[General]", f"[General]\nselected_profile=@ByteArray({self.active_profile})")
                mo2_ini.write_text(text, encoding="utf-8")
            self._log(f"  * Set active MO2 profile to: {self.active_profile}")

        elif action == "copy_directory":
            src_dir = self.curate_dir / task["source"]
            dst_dir = Path(self._resolve_tokens(task["dest"]))
            if not src_dir.exists():
                self._log(f"  * [WARN] Asset source folder not found yet: {src_dir}")
                return
            copied = 0
            for item in src_dir.rglob("*"):
                if item.is_file():
                    rel = item.relative_to(src_dir)
                    target_file = dst_dir / rel
                    target_file.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(item, target_file)
                    copied += 1
            self._log(f"  * Deployed {copied} shader/config files from {task['source']} -> {dst_dir}")

        elif action == "clean_shader_files":
            if not self.fo4_root:
                return
            removed = []
            for target in task.get("targets", []):
                p = self.fo4_root / target
                if p.is_file():
                    p.unlink()
                    removed.append(target)
                elif p.is_dir():
                    shutil.rmtree(p, ignore_errors=True)
                    removed.append(target + "/")
            if removed:
                self._log(f"  * Purged conflicting shader files from FO4 root: {', '.join(removed)}")

        elif action == "toggle_mo2_mods":
            modlist_file = Path(self._resolve_tokens("{PROFILE_DIR}/modlist.txt"))
            if not modlist_file.exists():
                self._log(f"  * [WARN] Profile modlist.txt not found: {modlist_file}")
                return
            enable_set = set(task.get("enable", []))
            disable_set = set(task.get("disable", []))
            lines = modlist_file.read_text(encoding="utf-8", errors="ignore").splitlines()
            new_lines = []
            for line in lines:
                raw = line[1:] if line.startswith(("+", "-")) else line
                if raw in enable_set:
                    new_lines.append("+" + raw)
                elif raw in disable_set:
                    new_lines.append("-" + raw)
                else:
                    new_lines.append(line)
            modlist_file.write_text("\n".join(new_lines) + "\n", encoding="utf-8")
            if enable_set:
                self._log(f"  * Enabled MO2 modules: {', '.join(enable_set)}")
            if disable_set:
                self._log(f"  * Disabled MO2 modules: {', '.join(disable_set)}")

        elif action == "copy_paid_creations":
            if not self.fo4_root:
                raise RuntimeError("Fallout 4 installation path could not be detected.")
            fo4_data = self.fo4_root / "Data"
            dest_dir = self.mo2_root / "mods" / task["dest_mod"]
            dest_dir.mkdir(parents=True, exist_ok=True)

            copied = 0
            for f in fo4_data.iterdir():
                if not f.is_file():
                    continue
                low = f.name.lower()
                if low.startswith("cc") and not low.startswith(FREE_AE_PREFIXES):
                    shutil.copy2(f, dest_dir / f.name)
                    copied += 1
            self._log(f"  * Copied {copied} Paid Anniversary Creations files into {task['dest_mod']} (Steam Data untouched)")

        elif action == "copy_penthouse_creations":
            if not self.fo4_root:
                raise RuntimeError("Fallout 4 installation path could not be detected.")
            fo4_data = self.fo4_root / "Data"
            dest_dir = self.mo2_root / "mods" / task["dest_mod"]
            dest_dir.mkdir(parents=True, exist_ok=True)

            copied = 0
            for f in fo4_data.iterdir():
                if f.is_file() and f.name.lower().startswith(PENTHOUSE_PREFIXES):
                    shutil.copy2(f, dest_dir / f.name)
                    copied += 1
            self._log(f"  * Copied {copied} Penthouse Bethesda.net Creations files into {task['dest_mod']} (Steam Data untouched)")

        elif action == "run_fallout34_builder":
            builder_script = self.curate_dir / "tasks" / "fallout34_auto.py"
            self._log("  * Launching automated Fallout 34 converter (this may take several minutes)...")
            proc = subprocess.Popen(
                ["py", "-3", str(builder_script), "--mo2-root", str(self.mo2_root), "--profile", task["profile"]],
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
            )
            assert proc.stdout is not None
            for line in proc.stdout:
                self._log("    " + line.rstrip())
            proc.wait()
            if proc.returncode != 0:
                raise RuntimeError(f"Fallout 34 automation exited with code {proc.returncode}")

        elif action == "apply_native_resolution":
            user32 = ctypes.windll.user32
            w, h = user32.GetSystemMetrics(0), user32.GetSystemMetrics(1)
            prefs = Path(self._resolve_tokens("{PROFILE_DIR}/Fallout4Prefs.ini"))
            self._write_ini_values(prefs, "Display", {"iSize W": str(w), "iSize H": str(h), "bFull Screen": "0", "bBorderless": "1"})
            self._log(f"  * Applied native monitor resolution ({w}x{h}) to {prefs.name}")

        elif action == "apply_auto_vram_tier":
            vram_gb = self._detect_gpu_vram_gb()
            if vram_gb >= 15.0:
                tier_id, label = "tier_ultra", f"Ultra Tier ({vram_gb:.1f} GB VRAM detected)"
            elif vram_gb >= 9.5:
                tier_id, label = "tier_mid", f"Balanced Tier ({vram_gb:.1f} GB VRAM detected)"
            else:
                tier_id, label = "tier_low", f"Performance Tier ({vram_gb:.1f} GB VRAM detected)"

            self._log(f"  * GPU Detection -> {label}")
            vram_step = next(s for s in self.steps if s["id"] == "vram_tier")
            tier_opt = next(o for o in vram_step["options"] if o["id"] == tier_id)
            for sub_task in tier_opt["tasks"]:
                self._execute_task(sub_task)

        elif action == "write_ini":
            ini_path = Path(self._resolve_tokens(task["file"]))
            self._write_ini_values(ini_path, task["section"], task["values"])
            self._log(f"  * Updated [{task['section']}] in {ini_path.name}")

    @staticmethod
    def _detect_gpu_vram_gb() -> float:
        try:
            ps_cmd = (
                "(Get-ItemProperty 'HKLM:\\SYSTEM\\ControlSet001\\Control\\Class\\{4d36e968-e325-11ce-bfc1-08002be10318}\\0*' "
                "-Name 'HardwareInformation.qwMemorySize' -ErrorAction SilentlyContinue | "
                "Sort-Object 'HardwareInformation.qwMemorySize' -Descending | "
                "Select-Object -First 1).'HardwareInformation.qwMemorySize'"
            )
            out = subprocess.check_output(["powershell", "-NoProfile", "-Command", ps_cmd], text=True).strip()
            if out.isdigit():
                return int(out) / (1024 ** 3)
        except Exception:
            pass
        return 8.0

    @staticmethod
    def _write_ini_values(ini_path: Path, section: str, values: dict[str, str]):
        ini_path.parent.mkdir(parents=True, exist_ok=True)
        cfg = configparser.ConfigParser(strict=False)
        cfg.optionxform = str
        if ini_path.exists():
            cfg.read(ini_path, encoding="utf-8")
        if not cfg.has_section(section):
            cfg.add_section(section)
        for k, v in values.items():
            cfg.set(section, k, str(v))
        with open(ini_path, "w", encoding="utf-8") as f:
            cfg.write(f, space_around_delimiters=False)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--mo2-root", default=r"D:\Claude\CURATEnasty")
    args = parser.parse_args()
    app = CURATEnastyWizard(Path(args.mo2_root))
    app.mainloop()
