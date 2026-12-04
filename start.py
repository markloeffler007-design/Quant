"""In VS Code öffnen und „Python-Datei ausführen“ anklicken."""

import importlib.util
import os
import subprocess
import sys
import venv
from pathlib import Path


ROOT = Path(__file__).resolve().parent


def main():
    if sys.version_info < (3, 11):
        raise SystemExit("Bitte in VS Code einen Python-Interpreter ab Version 3.11 auswählen.")
    python = sys.executable
    packages = ("psycopg", "dotenv", "matplotlib", "numpy")
    if any(importlib.util.find_spec(package) is None for package in packages):
        folder = ROOT / ".venv"
        python = folder / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
        if not python.is_file():
            print("Projektumgebung wird eingerichtet …", flush=True)
            venv.EnvBuilder(with_pip=True).create(folder)
        check = subprocess.run([python, "-c", "import psycopg, dotenv, matplotlib, numpy"], capture_output=True)
        if check.returncode:
            subprocess.run([python, "-m", "pip", "install", "-r", ROOT / "requirements.txt"], check=True)
    return subprocess.run([python, "-u", ROOT / "workflow.py"], cwd=ROOT).returncode


if __name__ == "__main__":
    sys.exit(main())
