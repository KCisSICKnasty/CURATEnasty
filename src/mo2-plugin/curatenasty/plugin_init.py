import json
import os
from pathlib import Path
import subprocess

import mobase
try:
    from PyQt6.QtCore import QTimer
    from PyQt6.QtWidgets import QApplication
except ModuleNotFoundError:
    from PyQt5.QtCore import QTimer
    from PyQt5.QtWidgets import QApplication


class CurateNastyGate(mobase.IPlugin):
    def __init__(self):
        super().__init__()
        self.organizer = None
        self.root = Path(__file__).resolve().parents[2]

    def init(self, organizer):
        self.organizer = organizer
        QTimer.singleShot(0, self.run_gate)
        return True

    def run_gate(self):
        manifest_path = self.root / "CURATEnasty" / "curatenasty.json"
        state_path = self.root / "CURATEnasty" / "[NoDelete]" / "state.json"
        gate_path = self.root / "CURATEnasty" / "[NoDelete]" / "gate.json"
        executable = self.root / "CURATEnasty.exe"
        if not manifest_path.is_file() or not executable.is_file():
            return
        if not self.organizer.pluginSetting(self.name(), "enabled"):
            return
        try:
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
            version = str(manifest["list"]["version"])
            state = json.loads(state_path.read_text(encoding="utf-8")) if state_path.is_file() else {}
            if str(state.get("manifestVersion", "")) == version:
                return
            gate = json.loads(gate_path.read_text(encoding="utf-8")) if gate_path.is_file() else {}
            if str(gate.get("manifestVersion", "")) == version and gate.get("status") in {"complete", "failed", "deferred"}:
                return
            subprocess.Popen([str(executable), str(self.root), "--hook-pid", str(os.getpid())], cwd=str(self.root))
            app = QApplication.instance()
            if app is not None:
                app.quit()
        except Exception as error:
            print(f"CURATEnasty startup gate failed: {error}")

    def name(self):
        return "CURATEnasty Gate"

    def author(self):
        return "kcissicknasty"

    def description(self):
        return "Runs CURATEnasty once after a modlist install or update."

    def version(self):
        return mobase.VersionInfo(0, 1, 0)

    def isActive(self):
        return bool(self.organizer.pluginSetting(self.name(), "enabled")) if self.organizer else True

    def enabledByDefault(self):
        return True

    def settings(self):
        return [mobase.PluginSetting("enabled", "Run CURATEnasty before the first Mod Organizer launch after an install or update.", True)]


def createPlugin():
    return CurateNastyGate()
