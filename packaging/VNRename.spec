# Recipe for VNRename.exe, the graphical version as a single file.
# Run on Windows from the project folder (see "Build the .exe" in README.md):
#     pyinstaller --noconfirm packaging/VNRename.spec

import re
from pathlib import Path

from PyInstaller.utils.win32.versioninfo import (
    FixedFileInfo, StringFileInfo, StringStruct, StringTable, VarFileInfo, VarStruct, VSVersionInfo,
)

ROOT = Path(SPECPATH).parent
ICON = ROOT / "vnrename" / "gui" / "icon.ico"
VERSION = re.search(r'__version__ = "([\d.]+)"', (ROOT / "vnrename" / "__init__.py").read_text("utf-8"))[1]
NUMBERS = tuple(int(n) for n in VERSION.split(".")) + (0,)

# Parts of Qt that PyInstaller adds by itself but this program never uses.
UNUSED = re.compile(
    r"opengl32sw\.dll|d3dcompiler_47\.dll|Qt6(Pdf|Svg|Network)\.dll|QtNetwork\.pyd|[\\/]translations[\\/]"
    r"|[\\/](generic|iconengines|platforminputcontexts|networkinformation|tls)[\\/]"
    r"|q(pdf|svg|tiff|tga|wbmp|icns|gif|offscreen|minimal)\.dll", re.IGNORECASE)

analysis = Analysis(
    [str(ROOT / "main_GUI.py")],
    pathex=[str(ROOT)],
    datas=[(str(ICON), "vnrename/gui")],
    excludes=["tkinter", "unittest", "pydoc", "rich"],
)
for name in ("binaries", "datas"):
    setattr(analysis, name, [entry for entry in getattr(analysis, name) if not UNUSED.search(entry[0])])

text = [StringStruct("ProductName", "VNRename"), StringStruct("FileDescription", "VNRename"),
        StringStruct("ProductVersion", VERSION), StringStruct("FileVersion", VERSION),
        StringStruct("OriginalFilename", "VNRename.exe")]

EXE(
    PYZ(analysis.pure),
    analysis.scripts,
    analysis.binaries,
    analysis.datas,
    name="VNRename",
    icon=str(ICON),
    console=False,
    upx=False,                       # packed files are more often mistaken for malware
    version=VSVersionInfo(
        ffi=FixedFileInfo(filevers=NUMBERS, prodvers=NUMBERS),
        kids=[StringFileInfo([StringTable("040904B0", text)]),
              VarFileInfo([VarStruct("Translation", [1033, 1200])])]),
)
