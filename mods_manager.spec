# -*- mode: python ; coding: utf-8 -*-
import argparse
import json
import os
import platform
import sys
from pathlib import Path

block_cipher = None

PROJECT_ROOT = os.path.dirname(os.path.abspath(SPEC))
CONFIG_ROOT = os.path.join(PROJECT_ROOT, 'config')

# Prefer DLLs from the Python environment during Windows dependency analysis.
python_dll_dir = Path(sys.base_prefix) / 'Library' / 'bin'
if sys.platform == 'win32' and python_dll_dir.is_dir():
    os.environ['PATH'] = os.pathsep.join(filter(None, (str(python_dll_dir), os.environ.get('PATH'))))

parser = argparse.ArgumentParser()
parser.add_argument('--channel', choices=('stable', 'dev', 'preview'), default='dev')
parser.add_argument('--version')
args = parser.parse_args()
app_info = json.loads((Path(CONFIG_ROOT) / 'app_info.json').read_text(encoding='utf-8'))
if args.version:
    app_info['current_version'] = args.version
app_info_path = Path(workpath) / 'app_info.json'
app_info_path.write_text(json.dumps(app_info, ensure_ascii=False), encoding='utf-8')

def get_icon_path():
    """根据平台返回图标路径"""
    system = platform.system()
    if system == 'Windows':
        icon_path = os.path.join(PROJECT_ROOT, 'icons', 'app_icon.ico')
        if os.path.exists(icon_path):
            print(f"使用图标文件: {icon_path}")
            return icon_path
        else:
            print(f"警告: 图标文件不存在: {icon_path}")
            return None
    elif system == 'Darwin':
        icon_path = os.path.join(PROJECT_ROOT, 'icons', 'app_icon.icns')
        if os.path.exists(icon_path):
            return icon_path
        return None
    else:
        return None

a = Analysis(
    ['main.py'],
    pathex=[PROJECT_ROOT],
    binaries=[],
    datas=[
        (os.path.join(PROJECT_ROOT, 'version.json'), '.'),
        (str(app_info_path), 'config'),
        (os.path.join(CONFIG_ROOT, 'log_config.json'), 'config'),
        (os.path.join(CONFIG_ROOT, 'ui_constants.json'), 'config'),
        (os.path.join(CONFIG_ROOT, 'i18n', '*.json'), 'config/i18n'),
        (os.path.join(CONFIG_ROOT, 'themes', '*.json'), 'config/themes'),
        (os.path.join(CONFIG_ROOT, 'styles', '*.qss'), 'config/styles'),
        (os.path.join(PROJECT_ROOT, 'icons'), 'icons'),
    ],
    hiddenimports=[
        'PyQt6',
        'PyQt6.QtCore',
        'PyQt6.QtGui',
        'PyQt6.QtWidgets',
        'watchdog',
        'watchdog.observers',
        'watchdog.events',
        'sqlite3',
        'xml',
        'xml.etree',
        'xml.etree.ElementTree',
        'xml.dom',
        'xml.sax',
        'xml.parsers',
    ],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[
        'plugins',
        'plugins_dev',
        'scripts',
        'tests',
        'docs',
        'cache',
        '.git',
        '.gitignore',
        '__pycache__',
        '*.pyc',
        '*.spec',
    ],
    win_no_prefer_redirects=False,
    win_private_assemblies=False,
    cipher=block_cipher,
    noarchive=False,
)

pyz = PYZ(a.pure, a.zipped_data, cipher=block_cipher)

exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.zipfiles,
    a.datas,
    [],
    name='YHModsManager' if args.channel == 'stable' else f'YHModsManager-{args.channel}',
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=True,
    upx_exclude=[],
    runtime_tmpdir=None,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    icon=get_icon_path(),
)
