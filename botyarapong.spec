# -*- mode: python ; coding: utf-8 -*-
import os
import sys

project_dir = SPECPATH
version_file = os.path.join(project_dir, "VERSION")
app_version = "1.0.0"

datas = [
    (os.path.join(project_dir, "fonts"), "fonts"),
]

if os.path.isfile(version_file):
    datas.append((version_file, "."))
    with open(version_file, "r", encoding="utf-8") as f:
        raw_version = f.read().strip().lstrip("v")
        if raw_version:
            app_version = raw_version

hiddenimports = [
    "engineio.async_drivers.threading",
    "engineio.async_drivers._websocket_wsgi",
    "werkzeug.serving",
    "simple_websocket",
    "websocket",
    "requests",
]

a = Analysis(
    [os.path.join(project_dir, "main.py")],
    pathex=[project_dir],
    binaries=[],
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=["tkinter", "unittest", "pytest"],
    noarchive=False,
)

pyz = PYZ(a.pure)

if sys.platform == "darwin":
    exe = EXE(
        pyz,
        a.scripts,
        [],
        exclude_binaries=True,
        name="botyarapong",
        debug=False,
        bootloader_ignore_signals=False,
        strip=False,
        upx=False,
        console=False,
        disable_windowed_traceback=False,
        argv_emulation=False,
        target_arch=None,
        codesign_identity=None,
        entitlements_file=None,
    )
    coll = COLLECT(
        exe,
        a.binaries,
        a.datas,
        strip=False,
        upx=False,
        name="botyarapong",
    )
    app = BUNDLE(
        coll,
        name="botyarapong.app",
        icon=None,
        bundle_identifier="com.dimasbotyara.botyarapong",
        version=app_version,
        info_plist={
            "CFBundleName": "botyarapong",
            "CFBundleDisplayName": "botyarapong",
            "CFBundleShortVersionString": app_version,
            "CFBundleVersion": app_version,
            "NSHighResolutionCapable": True,
        },
    )
else:
    exe = EXE(
        pyz,
        a.scripts,
        a.binaries,
        a.datas,
        [],
        name="botyarapong",
        debug=False,
        bootloader_ignore_signals=False,
        strip=False,
        upx=False,
        upx_exclude=[],
        runtime_tmpdir=None,
        console=False,
        disable_windowed_traceback=False,
        argv_emulation=False,
        target_arch=None,
        codesign_identity=None,
        entitlements_file=None,
    )
