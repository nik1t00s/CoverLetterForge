"""Совместимая точка запуска готового приложения, включая ScriptLauncher."""
from pathlib import Path
import subprocess

def main():
    executable = Path(__file__).resolve().parent / "dist/win-unpacked/CoverLetterForge.exe"
    if not executable.exists():
        raise SystemExit("Готовая сборка не найдена. Сначала выполните сборку по README.md.")
    subprocess.Popen([str(executable)], cwd=executable.parent)

if __name__ == "__main__":
    main()
