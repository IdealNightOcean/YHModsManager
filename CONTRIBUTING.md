# 贡献指南

本项目采用 **双许可模式**：
- 非商业用途：AGPL-3.0
- 商业用途：未经项目组书面授权，严禁任何形式的商业使用

## 贡献代码须知
所有提交的 Pull Request 代码，默认：
1. 贡献者拥有所提交代码的完整版权，且未侵犯任何第三方知识产权；
2. 你授予 **夜海泛用模组管理器（NightOcean's Mods Manager）** 项目永久、全球、非独占、免费的使用权
3. 允许项目组将贡献代码纳入本许可体系，仅用于非商业场景的分发与修改，且禁止任何商业用途；
4. 项目组有权对贡献代码进行修改、整合、分发，无需另行通知；
5. 贡献代码将纳入本项目双许可体系，遵循 [README](README.md) 中的许可证条款。

**如不同意以上条款，请勿提交代码。**

## 本地测试和打包

本地开发使用 Python 3.12。`tests/regression/` 是持续集成运行的回归测试集，`tests/integration/check_plugin_delivery.py` 验证 SDK 和插件包交付。

```powershell
python -m pip install -r requirements.txt
$env:QT_QPA_PLATFORM = "offscreen"
python -m unittest discover -s tests/regression -v
```

打包前运行 `python -m pip install -r requirements-build.txt`。`python build.py` 在 `main` 上默认构建正式版，在 `dev` 上默认构建开发版。可用 `--channel stable`、`--channel dev` 或 `--channel preview` 明确指定。

## 构建 Windows 预发行包

在 Windows x64 上使用 64 位 Python 3.12，记录本次构建所用的主程序和插件仓库提交。以下命令从主程序仓库根目录执行，示例插件仓库 `YHModsManagerPlugins` 位于相邻目录。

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

`build.py` 生成 `dist/preview/<版本>/YHModsManager-preview.exe`，`pack_plugins.py` 在插件仓库的 `plugins/` 下生成 `.vpkg` 文件。制作交付 ZIP 时，把 EXE、预发行说明、构建来源和许可证放在根目录，随包游戏插件放在 `plugins/game/`，随包功能插件放在 `plugins/feature/`。保留两仓库的对应源码、SDK wheel 和 `SHA256SUMS.txt` 作为独立的发布附件。

从最终 ZIP 解压到新的可写目录，验收启动、插件加载和模组方案保存。GitHub Release 标记为 **Pre-release**，发布说明明确指出 Windows ZIP 是用户下载入口。预发行包通过发布页手动更新，发布时继续使用现有的稳定版 `version.json`。

## 生成正式版更新清单

正式版从 GitHub Pages 读取仓库根目录的 `version.json`。允许程序内更新的版本先填入平台的 HTTPS 下载地址，再用实际上传的 ZIP 生成文件名、大小和 SHA-256。

```powershell
python scripts/update_release_manifest.py windows dist/YHModsManager_vX.Y.Z_Windows.zip
```

工具会核对文件名和下载地址并验证 ZIP。将生成的清单与对应产物一起发布。
