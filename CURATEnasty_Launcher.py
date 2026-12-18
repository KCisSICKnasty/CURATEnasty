import subprocess
from pathlib import Path
import mobase


class CURATEnastyLauncher(mobase.IPlugin):
    def __init__(self):
        super().__init__()
        self._organizer: mobase.IOrganizer | None = None

    def init(self, organizer: mobase.IOrganizer) -> bool:
        self._organizer = organizer
        self._organizer.onUserInterfaceInitialized(self._on_ui_initialized)
        return True

    def name(self) -> str:
        return "CURATEnasty Post-Setup Gatekeeper"

    def author(self) -> str:
        return "SICKnasty"

    def description(self) -> str:
        return "Forces the CURATEnasty Post-Setup Wizard on first launch after Wabbajack installation."

    def version(self) -> mobase.VersionInfo:
        return mobase.VersionInfo(1, 2, 0, mobase.ReleaseType.FINAL)

    def isActive(self) -> bool:
        return True

    def settings(self) -> list[mobase.PluginSetting]:
        return []

    def _on_ui_initialized(self, main_window) -> None:
        mo2_dir = Path(self._organizer.basePath())
        curate_dir = mo2_dir / "CURATEnasty"
        lock_file = curate_dir / ".setup_complete"
        if lock_file.exists():
            return

        exe_path = curate_dir / "CURATEnasty.exe"
        py_path = curate_dir / "CURATEnasty.pyw"
        if exe_path.exists():
            subprocess.run([str(exe_path), "--mo2-root", str(mo2_dir)], cwd=str(curate_dir))
        elif py_path.exists():
            subprocess.run(["pyw", "-3", str(py_path), "--mo2-root", str(mo2_dir)], cwd=str(curate_dir))


def createPlugin() -> mobase.IPlugin:
    return CURATEnastyLauncher()
