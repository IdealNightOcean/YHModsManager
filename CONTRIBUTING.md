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

## 本地打包

本地开发使用 Python 3.12。打包前安装依赖。

```powershell
python -m pip install -r requirements.txt
python -m pip install -r requirements-build.txt
```

`python build.py` 在 `main` 上默认构建正式版，在 `dev` 上默认构建开发版。可用 `--channel stable`、`--channel dev` 或 `--channel preview` 明确指定。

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
python "$pluginRepo/pack_plugins.py"
```

`build.py` 生成 `dist/preview/<版本>/YHModsManager-preview.exe`，`pack_plugins.py` 在插件仓库的 `plugins/` 下生成 `.vpkg` 文件。制作交付 ZIP 时，把 EXE、预发行说明、构建来源和许可证放在根目录，随包游戏插件放在 `plugins/game/`，随包功能插件放在 `plugins/feature/`。SDK wheel 作为独立附件上传。主程序源码使用 GitHub 随 Release 标签生成的 `Source code` 归档。构建来源中记录插件仓库的准确提交链接。

从最终 ZIP 解压到新的可写目录，验收启动、插件加载和模组方案保存。GitHub Release 标记为 **Pre-release**，发布说明明确指出 Windows ZIP 是用户下载入口。预发行包通过发布页分发，更新检查仍读取正式版清单。

## 生成正式版更新清单

源码运行与所有构建均读取远端 `main` 的 `version.json`。先把 Windows 程序 ZIP 上传到 GitHub Release，在清单中填入对应的 HTTPS 下载地址，再运行以下命令。

```powershell
python scripts/update_release_manifest.py --from-release
```

脚本从 Release 下载程序 ZIP，确认压缩包可打开，并填写文件名和大小。提交生成的 `version.json`。如果替换了 Release 上的程序 ZIP，重新运行同一命令即可同步文件信息。
