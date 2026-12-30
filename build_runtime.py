"""Build the onedir Windows runtime and optionally install it in AppData."""
from __future__ import annotations

import argparse
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--install", action="store_true", help="Install after a successful build")
    args = parser.parse_args()
    try:
        from ecl_icon import save_icon_files
        save_icon_files(str(ROOT))
        subprocess.run([sys.executable, "-m", "PyInstaller", "--clean", "--noconfirm",
                        str(ROOT / "ecl_runtime.spec")], cwd=ROOT, check=True)
        if args.install:
            from install_ecl import install
            destination = install()
            print(f"Installed ECL Runtime to {destination}")
            print("Open a new Command Prompt, then run: ecl --version")
            print("Windows Explorer is registered to open .ecl files in a terminal with the ECL logo.")
    except (ImportError, OSError, subprocess.CalledProcessError) as exc:
        print(f"ECL build failed: {exc}", file=sys.stderr)
        return 1
    print("Build complete. This app is unsigned; do not bypass or exclude any Defender warning.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
