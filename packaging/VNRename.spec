# Recipe for both programs, each as a single file:
#     VNRename.exe      the graphical version
#     VNRename-CLI.exe  the terminal version
# Run on Windows from the project folder (see "Build the .exe files" in README.md):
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



def build(script: str, name: str, console: bool, datas: list, excludes: list) -> None:
    analysis = Analysis([str(ROOT / script)], pathex=[str(ROOT)], datas=datas,
                        excludes=["tkinter", "unittest", "pydoc", *excludes])
    for kind in ("binaries", "datas"):
        setattr(analysis, kind, [entry for entry in getattr(analysis, kind) if not UNUSED.search(entry[0])])
    text = [StringStruct("ProductName", "VNRename"), StringStruct("FileDescription", name),
            StringStruct("ProductVersion", VERSION), StringStruct("FileVersion", VERSION),
            StringStruct("OriginalFilename", f"{name}.exe")]
    EXE(
        PYZ(analysis.pure),
        analysis.scripts,
        analysis.binaries,
        analysis.datas,
        name=name,
        icon=str(ICON),
        console=console,
        upx=False,                       # packed files are more often mistaken for malware
        version=VSVersionInfo(
            ffi=FixedFileInfo(filevers=NUMBERS, prodvers=NUMBERS),
            kids=[StringFileInfo([StringTable("040904B0", text)]),
                  VarFileInfo([VarStruct("Translation", [1033, 1200])])]),
    )


build("main_GUI.py", "VNRename", False, [(str(ICON), "vnrename/gui")], ["rich"])
build("main_CLI.py", "VNRename-CLI", True, [], ["PyQt6"])
