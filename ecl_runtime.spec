# -*- mode: python ; coding: utf-8 -*-
from pathlib import Path
from PyInstaller.utils.hooks import collect_submodules

ROOT = Path(SPECPATH)

analysis = Analysis(
    [str(ROOT / "main.py")],
    pathex=[str(ROOT)],
    binaries=[],
            datas=[(str(ROOT / "docs"), "docs"),
                (str(ROOT / "assets" / "icons"), "assets/icons"),
                (str(ROOT / "Glossy Green ECL Hexagon Logo.png"), ".")],
    hiddenimports=(
        collect_submodules("pystray")
        + ["psutil", "PIL.Image", "PIL.ImageDraw", "PIL.ImageFont", "PIL.ImageTk",
           "tkinter", "tkinter.ttk", "tkinter.messagebox", "tkinter.simpledialog"]
    ),
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[],
    noarchive=False,
    optimize=0,
)
pyz = PYZ(analysis.pure)
executable = EXE(
    pyz,
    analysis.scripts,
    [],
    exclude_binaries=True,
    name="ECL Runtime",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=True,
    disable_windowed_traceback=False,
    icon=str(ROOT / "ecl.ico"),
)
collection = COLLECT(
    executable,
    analysis.binaries,
    analysis.datas,
    strip=False,
    upx=False,
    upx_exclude=[],
    name="ECL Runtime",
)
