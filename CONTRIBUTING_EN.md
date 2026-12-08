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

## Local builds

Use Python 3.12 for local development. Install the dependencies before building.

```powershell
python -m pip install -r requirements.txt
python -m pip install -r requirements-build.txt
```

By default, `python build.py` builds the stable channel on `main` and the dev channel on `dev`. Choose a channel explicitly with `--channel stable`, `--channel dev`, or `--channel preview`.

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
python "$pluginRepo/pack_plugins.py"
```

`build.py` produces `dist/preview/<version>/YHModsManager-preview.exe`. `pack_plugins.py` writes `.vpkg` files under `plugins/` in the companion repository. Put the EXE, release notes, build provenance, and license files at the root of the distribution ZIP. Put bundled game plugins under `plugins/game/` and bundled feature plugins under `plugins/feature/`. Upload the SDK wheel as a separate asset. Use the `Source code` archives GitHub generates for the release tag and link to the exact companion repository commit in the build provenance.

Extract the final ZIP to a fresh writable folder and verify startup, plugin loading, and profile saves. Mark the GitHub release as a **Pre-release** and identify the Windows ZIP as the user download. Distribute previews through the release page. Preview builds check the stable manifest for updates.

## Generating the stable update manifest

Source runs and all builds read `version.json` from the remote `main` branch. Upload the Windows application ZIP to GitHub Releases, enter its HTTPS download URL in the manifest, and run the following command.

```powershell
python scripts/update_release_manifest.py --from-release
```

The script downloads the published application ZIP, checks that it opens, and records its filename and size. Commit the generated `version.json`. If you replace the uploaded ZIP, rerun the same command to refresh the file information.
