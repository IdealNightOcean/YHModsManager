# Contributing Guide

This project adopts a **Dual Licensing Model**:
- Non-Commercial Use: AGPL-3.0
- Commercial Use: Any form of commercial use is strictly prohibited without written authorization from the project team

## Code Contribution Notice

For all submitted Pull Request code, by default:

1. The contributor owns the complete copyright of the submitted code and has not infringed any third-party intellectual property rights;
2. You grant **NightOcean's Mods Manager** project permanent, global, non-exclusive, free usage rights;
3. You allow the project team to incorporate contributed code into this licensing system, only for non-commercial distribution and modification, and prohibit any commercial use;
4. The project team has the right to modify, integrate, and distribute contributed code without further notice;
5. Contributed code will be incorporated into this project's dual licensing system, subject to the license terms in [README](README.md).

**If you do not agree to the above terms, please do not submit code.**

## Local tests and builds

Use Python 3.12 for local development. CI runs the regression suite in `tests/regression/`. The delivery check in `tests/integration/check_plugin_delivery.py` verifies the SDK and plugin packages.

```powershell
python -m pip install -r requirements.txt
$env:QT_QPA_PLATFORM = "offscreen"
python -m unittest discover -s tests/regression -v
```

Install build dependencies with `python -m pip install -r requirements-build.txt`. By default, `python build.py` builds the stable channel on `main` and the dev channel on `dev`. Choose a channel explicitly with `--channel stable`, `--channel dev`, or `--channel preview`.

## Building a Windows pre-release

Use 64-bit Python 3.12 on Windows x64 and record the host and companion repository commits used for the build. Run these commands from the host repository root with `YHModsManagerPlugins` checked out next to it.

```powershell
$version = '2.0.0-rc.1'
$sdkDir = "dist/preview/$version/sdk"
$pluginRepo = (Resolve-Path ../YHModsManagerPlugins).Path
python build.py --channel preview --version $version
python -m pip wheel --no-deps --wheel-dir $sdkDir ./yh_mods_manager_sdk
$wheel = Get-ChildItem -LiteralPath $sdkDir -Filter *.whl
python -m pip install --force-reinstall --no-deps $wheel.FullName
python -I tests/integration/check_plugin_delivery.py "$pluginRepo/plugins_dev"
python "$pluginRepo/pack_plugins.py"
```

`build.py` produces `dist/preview/<version>/YHModsManager-preview.exe`. `pack_plugins.py` writes `.vpkg` files under `plugins/` in the companion repository. Put the EXE, release notes, build provenance, and license files at the root of the distribution ZIP. Put bundled game plugins under `plugins/game/` and bundled feature plugins under `plugins/feature/`. Attach the corresponding sources for both repositories, the SDK wheel, and `SHA256SUMS.txt` as separate release assets.

Extract the final ZIP to a fresh writable folder and verify startup, plugin loading, and profile saves. Mark the GitHub release as a **Pre-release** and identify the Windows ZIP as the user download. Preview updates are manual downloads from the release page. Keep the existing stable `version.json` in use when publishing a preview.

## Generating the stable update manifest

Stable builds read the root `version.json` from GitHub Pages. For a release that supports in-app updates, set its platform's HTTPS asset URL in `version.json`, then use the uploaded ZIP to fill in the filename, size, and SHA-256.

```powershell
python scripts/update_release_manifest.py windows dist/YHModsManager_vX.Y.Z_Windows.zip
```

The script checks the filename against the download URL and validates the ZIP. Publish the generated manifest with the matching asset.
