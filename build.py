"""
打包脚本 - 将主程序打包为自包含的一键程序
使用方法: python build.py
"""

import argparse
import hashlib
import json
import os
import re
import subprocess
import sys
import tempfile
import zipfile
from datetime import date
from pathlib import Path
from urllib.parse import urljoin

from scripts.update_release_manifest import write_manifest

ROOT = Path(__file__).resolve().parent


def default_channel() -> str:
    try:
        result = subprocess.run(["git", "branch", "--show-current"], cwd=ROOT,
                                capture_output=True, text=True, check=True)
        branch = result.stdout.strip()
    except (OSError, subprocess.CalledProcessError):
        branch = ""
    if branch:
        return "stable" if branch == "main" else "dev"
    return "stable" if os.environ.get("GITHUB_REF") == "refs/heads/main" else "dev"


def write_dev_update(executable: Path, feed: Path, version: str, manifest_url: str) -> Path:
    feed.mkdir(parents=True, exist_ok=True)
    name = f"YHModsManager-dev-v{version}-Windows.zip"
    package = feed / name
    with tempfile.TemporaryDirectory(dir=feed) as work:
        candidate = Path(work) / name
        with zipfile.ZipFile(candidate, "w", compression=zipfile.ZIP_DEFLATED) as archive:
            archive.write(executable, executable.name)
        with candidate.open("rb") as stream:
            checksum = hashlib.file_digest(stream, "sha256").hexdigest()
            size = os.fstat(stream.fileno()).st_size
        candidate.replace(package)

    manifest = feed / "version.json"
    write_manifest(manifest, {
        "channel": "dev",
        "latest_version": version,
        "release_date": date.today().isoformat(),
        "release_notes": f"Dev build {version}",
        "platforms": {"windows": {
            "download_url": urljoin(manifest_url, name),
            "file_name": name,
            "file_size": size,
            "sha256": checksum,
        }},
    })
    return manifest


def check_pyinstaller():
    """检查 PyInstaller 是否安装"""
    try:
        import PyInstaller
        print(f"PyInstaller 版本: {PyInstaller.__version__}")
        return True
    except ImportError:
        print("错误: PyInstaller 未安装")
        print("请运行: python -m pip install -r requirements-build.txt")
        return False


def ensure_icon_exists():
    """确保图标文件存在"""
    icon_path = os.path.join(os.path.dirname(__file__), 'icons', 'app_icon.ico')
    if os.path.exists(icon_path):
        print(f"图标文件已存在: {icon_path}")
        return True
    
    print("图标文件不存在，正在生成...")
    create_icon_script = os.path.join(os.path.dirname(__file__), 'scripts', 'create_icon.py')
    if os.path.exists(create_icon_script):
        result = subprocess.run([sys.executable, create_icon_script], capture_output=True)
        if result.returncode == 0:
            print("图标生成成功")
            return True
        else:
            print(f"图标生成失败: {result.stderr.decode()}")
            return False
    else:
        print(f"错误: 找不到图标生成脚本 {create_icon_script}")
        return False


def build():
    """执行打包"""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--channel", choices=("stable", "dev", "preview"), help="默认由 Git 分支决定")
    parser.add_argument("--version", help="指定预发行版本，或生成指定版本的 Windows dev 本地更新包")
    args = parser.parse_args()
    channel = args.channel or default_channel()
    app_info = json.loads((ROOT / "config" / "app_info.json").read_text(encoding="utf-8"))
    version = args.version if args.version is not None else app_info["current_version"]
    if channel == "preview":
        if args.version is None or not re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+-rc\.[1-9][0-9]*", version):
            parser.error("preview 构建需要指定候选版本，例如 --version 2.0.0-rc.1")
    else:
        if not re.fullmatch(r"[0-9]+(?:\.[0-9]+)*", version):
            parser.error("版本必须是以句点分隔的数字，例如 1.1.1.2")
        if args.version is not None and (channel != "dev" or sys.platform != "win32"):
            parser.error("--version 用于 Windows dev 更新构建或 preview 构建")

    if not check_pyinstaller():
        sys.exit(1)

    if not ensure_icon_exists():
        print("警告: 图标文件不存在，打包将不使用图标")

    print("\n" + "=" * 50)
    print("开始打包 YHModsManager 主程序")
    print("=" * 50 + "\n")

    dist = ROOT / "dist"
    output = dist if channel == "stable" else dist / channel / version
    workpath = ROOT / "build" / channel
    spec_file = ROOT / "mods_manager.spec"
    cmd = [sys.executable, "-m", "PyInstaller", "--noconfirm", "--distpath", str(output),
           "--workpath", str(workpath), str(spec_file), "--", "--channel", channel, "--version", version]

    print(f"执行命令: {' '.join(cmd)}")

    result = subprocess.run(cmd, cwd=ROOT)
    if result.returncode:
        print("\n打包失败!")
        sys.exit(result.returncode)

    name = "YHModsManager" if channel == "stable" else f"YHModsManager-{channel}"
    executable = output / (name + ".exe" if sys.platform == "win32" else name)
    print(f"打包成功: {executable}")
    if channel == "dev" and args.version is not None:
        manifest = write_dev_update(executable, dist / "dev-updates", version, app_info["dev_version_check_url"])
        print(f"本地更新清单: {manifest}")


if __name__ == "__main__":
    build()
