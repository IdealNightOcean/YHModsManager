import argparse
import hashlib
import json
import ntpath
import os
import shutil
import tempfile
import zipfile
from pathlib import Path
from urllib.parse import unquote, urlsplit
from urllib.request import urlopen

ROOT = Path(__file__).resolve().parents[1]
PLATFORMS = ("windows", "linux", "macos")


def _artifact_name(url: str) -> str:
    download = urlsplit(url)
    name = unquote(download.path.rsplit("/", 1)[-1])
    if (download.scheme != "https" or not download.hostname or not name.lower().endswith(".zip")
            or ntpath.basename(name) != name):
        raise ValueError("Download URL must identify an HTTPS ZIP asset")
    return name


def _update_artifact(platform_info: dict, artifact: Path) -> None:
    if _artifact_name(platform_info["download_url"]) != artifact.name:
        raise ValueError("Artifact name must match the HTTPS download URL")
    with artifact.open("rb") as source:
        with zipfile.ZipFile(source) as archive:
            invalid_member = archive.testzip()
            if invalid_member is not None:
                raise ValueError(f"Invalid ZIP member: {invalid_member}")
        source.seek(0)
        digest = hashlib.file_digest(source, "sha256").hexdigest()
        size = os.fstat(source.fileno()).st_size

    platform_info.update(file_name=artifact.name, file_size=size, sha256=digest)


def write_manifest(path: Path, manifest: dict) -> None:
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent, delete=False) as stream:
            temporary = Path(stream.name)
            json.dump(manifest, stream, indent=2, ensure_ascii=False)
            stream.write("\n")
        temporary.replace(path)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def _read_release_manifest(manifest_path: Path) -> dict:
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    if manifest.get("channel") != "stable":
        raise ValueError("The release manifest must use the stable channel")
    return manifest


def update_manifest(manifest_path: Path, platform: str, artifact: Path) -> None:
    manifest = _read_release_manifest(manifest_path)
    _update_artifact(manifest["platforms"][platform], artifact)
    write_manifest(manifest_path, manifest)


def refresh_release_manifest(manifest_path: Path) -> None:
    manifest = _read_release_manifest(manifest_path)
    with tempfile.TemporaryDirectory() as directory:
        for platform in PLATFORMS:
            platform_info = manifest["platforms"].get(platform, {})
            url = platform_info.get("download_url")
            if not url:
                continue
            artifact = Path(directory) / _artifact_name(url)
            with urlopen(url, timeout=60) as response, artifact.open("wb") as target:
                shutil.copyfileobj(response, target)
            _update_artifact(platform_info, artifact)
            artifact.unlink()
    write_manifest(manifest_path, manifest)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Fill update metadata from the release ZIP")
    parser.add_argument("platform", nargs="?", choices=PLATFORMS)
    parser.add_argument("artifact", nargs="?", type=Path)
    parser.add_argument("--from-release", action="store_true", help="Download and verify published ZIP assets")
    parser.add_argument("--manifest", type=Path, default=ROOT / "version.json")
    args = parser.parse_args()
    try:
        if args.from_release and args.platform is None and args.artifact is None:
            refresh_release_manifest(args.manifest)
        elif not args.from_release and args.platform and args.artifact:
            update_manifest(args.manifest, args.platform, args.artifact)
        else:
            parser.error("Specify PLATFORM and ARTIFACT, or use --from-release")
    except (OSError, ValueError, KeyError, zipfile.BadZipFile) as error:
        parser.exit(1, f"{error}\n")
