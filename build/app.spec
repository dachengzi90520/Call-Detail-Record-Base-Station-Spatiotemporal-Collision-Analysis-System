# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller 打包配置（由 build\\build.py 通过环境变量驱动，勿手工改）。

环境变量：
  PKG_ROOT     项目根目录
  PKG_NAME     产物名称
  PKG_MODE     onedir | onefile
  PKG_CONSOLE  1 控制台子程序（仅验证用） / 0 窗口模式
"""

import os

ROOT = os.environ["PKG_ROOT"]
NAME = os.environ["PKG_NAME"]
CONSOLE = os.environ.get("PKG_CONSOLE", "0") == "1"
ONEFILE = os.environ.get("PKG_MODE", "onedir") == "onefile"
HERE = os.path.abspath(SPECPATH)
ICON = os.path.join(HERE, "icon.ico")
VERSION = os.path.join(HERE, "version_info.txt")

hiddenimports = [
    "app",
    "app.__main__",
    "app.spec",
    "app.loader",
    "app.engine",
    "app.exporter",
    "app.pipeline",
    "app.gui",
    "app.gui.theme",
    "app.gui.widgets",
    "app.gui.dnd",
    "app.gui.main_window",
    "tkinter",
    "tkinter.ttk",
    "tkinter.font",
    "tkinter.filedialog",
    "tkinter.messagebox",
    "polars",
    "polars.io",
    "polars.io.spreadsheet",
    "fastexcel",
    "xlsxwriter",
]

a = Analysis(
    [os.path.join(ROOT, "main.py")],
    pathex=[ROOT],
    binaries=[],
    datas=[],
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=["tkinter.test", "pytest", "test"],
    noarchive=False,
)
pyz = PYZ(a.pure)

if ONEFILE:
    exe = EXE(
        pyz,
        a.scripts,
        a.binaries,
        a.datas,
        [],
        name=NAME,
        debug=False,
        strip=False,
        upx=False,
        console=CONSOLE,
        disable_windowed_traceback=False,
        icon=ICON,
        version=VERSION,
    )
else:
    exe = EXE(
        pyz,
        a.scripts,
        [],
        exclude_binaries=True,
        name=NAME,
        debug=False,
        strip=False,
        upx=False,
        console=CONSOLE,
        disable_windowed_traceback=False,
        icon=ICON,
        version=VERSION,
    )
    coll = COLLECT(
        exe,
        a.binaries,
        a.datas,
        strip=False,
        upx=False,
        name=NAME,
    )
