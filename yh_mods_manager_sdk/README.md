# VibeUI Plugin SDK

插件开发SDK，提供插件开发所需的所有接口、类型定义和基类。

## 安装

```bash
pip install yh_mods_manager_sdk-2.0.2-py3-none-any.whl
```

## 插件版本声明

在 `manifest.json` 中用 `plugin_version` 声明插件自己的版本。游戏和功能插件都可用 `supported_app_versions` 声明支持的主程序版本，游戏插件还可用 `supported_game_versions` 声明支持的游戏版本。

```json
{
  "plugin_version": "2.3.0",
  "supported_app_versions": ["1.1.1", "2.*"],
  "supported_game_versions": ["1.6.*"]
}
```

每个版本列表中的条件满足任意一个即可。`1.1.1` 是精确版本，`1.6.*` 匹配 `1.6` 系列，`*` 匹配任意版本。省略字段或使用空列表表示未声明。游戏版本由适配器的 `detect_game_version(paths)` 或解析器的 `game_version` 提供，检测不到时仍会检查主程序版本。版本范围不符时用户可继续尝试安装，安装在下次启动验证成功后完成。`sdk_major` 不匹配、插件包损坏或启动验证失败时，主程序会报告原因并恢复安装前的状态。

## 功能特性

- **完全解耦**：插件开发者无需获取主程序源码
- **类型安全**：完整的类型提示支持
- **双插件体系**：支持游戏插件和功能插件
- **可扩展 Mod 身份**：SDK 2 提供 `ModIdentity` 和 `ModParserBase.get_mod_identity()`，
  插件可定义稳定的复合身份键及依赖引用名，不要求存在特定 info 文件。

## Mod 身份与来源（SDK 2）

使用 ModIdentity 定义游戏身份键，ModSource(type, provider, item_id) 定义来源。
二者共同生成不带来源后缀的 mod-v2 内部 ID。来源判断只读取 source；
mod_type 保留游戏/UI 分类用途。解析器接收 source 参数并传给 Mod。

~~~python
from yh_mods_manager_sdk import Mod, ModIdentity, ModSource

source = ModSource("workshop", "steam", "3384188692")
identity = ModIdentity(("mygame-v2", logical_name, native_id))
mod = Mod(id=identity.to_mod_id(source), original_id=logical_name,
          identity=identity, source=source)
~~~

ModParserBase.get_mod_identity(mod) 可提供自定义身份，默认使用 original_id。
_add_mod 在去重前生成 ID，不依赖特定 metadata 文件。
reference_ids 可单独定义依赖引用；写回游戏使用原生元数据，不能解析内部 ID。

方案采用 format_version=2，明文保存名称、身份键和结构化来源。
移除旧 ID、旧方案和扁平来源字段的兼容与迁移逻辑，游戏插件需为 SDK 2 重新打包。
游戏插件和功能插件的源码清单都须显式声明 `"sdk_major": 2`。插件包由当前 SDK 生成，其中的 `plugin_type` 和 `entry_point` 是必填字段。替换已启用的游戏插件或已启动的功能插件后，重启主程序应用新包。

当前插件开发请安装经过交付检查的 SDK 2 wheel，从 `yh_mods_manager_sdk` 导入基类、类型和事件。
游戏切换由 `get_subscribed_events` 订阅 `PluginEventType.GAME_CHANGED`，并在 `on_event` 处理。

一次 Mod 操作提交后，`MOD_ENABLED` 与 `MOD_DISABLED` 按受影响的 Mod 发出。批量操作的
`MOD_LIST_CHANGED` 与 `MOD_ORDER_CHANGED` 事件提供 `revision`、`mod_ids`、`enabled_order`
和 `disabled_order`。只有单个 Mod 受影响时，汇总事件才会填充 `mod_id`。

存档解析和导入方案生成使用 `SaveImportContextProtocol` 查询任务开始时的游戏路径、
Mod、标识索引和元数据。后台任务在快照上工作，存档解析器通过返回值交付结果。
扫描的元数据处理钩子接收本次扫描的 Mod 和元数据参数。管理器在扫描应用完成时一次性更新。

解析器可把版本声明写入 `Mod.supported_versions`，由 `VersionCompatibilityAnalyzer`
统一生成版本问题。游戏插件必须提供 `version_key` 或纯函数 `matches_version(当前版本, 支持版本)` 来定义比较规则。同一次扫描中的相同版本声明使用同一个比较结果。
`IssueReport.details_key` 可指定翻译键，此时 `details` 提供格式化参数，由宿主界面翻译。

主程序使用 `GameAdapter.launch_game(LaunchMethod, manager_collection)` 启动游戏。
该入口先执行可选的 `prepare_for_launch`，准备成功后调用对应的原生或 Steam 启动方法。
需要写入游戏配置的插件应为每种启动方式指定一处写入步骤。若直接调用原生或 Steam
方法也需写入，则由两者共用一个写入入口。

多个插件变体可在各自的源码清单中声明 `"source_dir": "../SharedGame"`，
从同级目录共用实现。打包器将该目录的内容放入各变体的独立包，并使用变体清单。
`source_dir` 为构建字段，路径范围限于插件目录及其同级目录。

完整约定参阅主项目的 [Mod 身份扩展文档](../docs/Mod身份扩展.md)。

## 游戏插件页面

游戏适配器可通过 `get_pages(manager_collection)` 返回 `PluginPage(id, title, widget_factory)`，将页面放到主窗口导航中。
首次选中页面时，宿主在界面线程调用 `widget_factory(context)`。工厂返回一个新的、无父级的 `QWidget`，由宿主管理。`before_mod_sort=True` 将页面入口放在 Mod 排序前面。
切换游戏或修改游戏路径会销毁已创建的页面。使用 `context.create_toggle_lists(未启用标题, 已启用标题)` 可复用主程序的固定顺序双栏。控件的 `set_entries(未启用分组, 已启用分组, 选中 ID)` 接收由分组名和 `ToggleListEntry` 列表组成的分组，`toggle_requested` 传出条目 ID 列表和目标启用状态，`selection_changed` 传出选中 ID。

插件页面可以编辑当前方案的 `game_options`。调用 `context.get_profile_options()` 获取设置和未保存状态，调用 `context.set_profile_options(options)` 更新待保存的设置，传入 `None` 撤销修改。页面可监听 `context.profile_options_changed`，并用 `context.save_profile()` 保存整个方案。适配器通过 `get_default_profile_options(paths)` 提供初始设置，从 `config_manager.get_active_profile()` 获取启动时要应用的已保存方案。

游戏插件可以用 `get_profile_export(manager_collection)` 在 MOD 配置菜单提供一个额外的 JSON 导出入口。返回 `ProfileExport(title, write)`，其中 `write(name, profile, path)` 接收当前已保存方案，返回需要显示的提示文本或空字符串。

`get_profile_import(manager_collection)` 可提供 `ProfileImporter(title, read)`，由 `read(path)` 返回方案名和已转换的 `ModProfile`。主程序负责方案命名冲突、缺失模组确认和保存。

`get_game_setting_choices(manager_collection)` 可在游戏设置中添加选项。适配器用 `config_manager.get_game_setting(key, default)` 读取所选值。用户保存方案时，主程序调用 `on_profile_saved(manager_collection, name, profile)`。启动和导出时的内部保存由各自流程处理。
页面可提供 `details_signal`。该函数从页面控件返回一个接收单个对象的 Qt 信号。发出 `ItemDetails(item=mod, sections=...)` 更新共享详情栏，发出 `None` 清除选中项。通过 `sections` 指定页面支持的区块，用户在详情面板设置中控制这些区块的显示。详情使用专用的展示项。填写页面内稳定的 `item.id` 可保存自定义标签、颜色、名称和备注。固定顺序的开关列表使用同一个 ID 时会同步显示自定义名称和颜色。

## 快速开始

### 功能插件示例

```python
from yh_mods_manager_sdk import (
    FeaturePlugin,
    PluginMenuItem,
    PluginEventType,
    PluginEvent,
    Mod,
)
from typing import List, Tuple, Optional, Any, TYPE_CHECKING

if TYPE_CHECKING:
    from yh_mods_manager_sdk import ManagerCollectionProtocol


class MyPlugin(FeaturePlugin):
    """我的功能插件"""
    
    PLUGIN_ID = "my_plugin"
    PLUGIN_NAME = "My Plugin"
    PLUGIN_VERSION = "1.0.0"
    PLUGIN_AUTHOR = "Your Name"
    PLUGIN_DESCRIPTION = "A sample feature plugin"
    
    def get_menu_items(self) -> List[PluginMenuItem]:
        """添加菜单项"""
        return [
            PluginMenuItem(
                id="my_action",
                label="My Action",
                action_id="do_something",
                shortcut="Ctrl+M",
            )
        ]
    
    @staticmethod
    def get_subscribed_events() -> List[PluginEventType]:
        """订阅事件"""
        return [PluginEventType.MOD_LIST_CHANGED]
    
    def on_initialize(self, manager_collection: "ManagerCollectionProtocol") -> Tuple[bool, str]:
        """初始化插件"""
        mod_manager = manager_collection.get_mod_manager()
        if mod_manager:
            mods = mod_manager.get_all_mods()
            self._logger.info(f"Loaded {len(mods)} mods")
        return True, ""
    
    def on_menu_action(self, action_id: str, manager_collection: "ManagerCollectionProtocol") -> Optional[Any]:
        """处理菜单动作"""
        if action_id == "do_something":
            self._logger.info("Action triggered!")
            return {"success": True}
        return None
    
    def on_event(self, event: PluginEvent) -> None:
        """处理事件"""
        if event.event_type == PluginEventType.MOD_LIST_CHANGED:
            mods = event.get("mods", [])
            self._logger.info(f"Mod list changed, now has {len(mods)} mods")
```

### 游戏适配器示例

```python
from yh_mods_manager_sdk import (
    GameAdapter,
    PluginConfig,
    ModParserBase,
    Mod,
    ModType,
    GamePaths,
    ModIDUtils,
    ModSource,
    I18nProtocol,
    ManagerCollectionProtocol,
)
from typing import Optional, List, Tuple
import os
import subprocess


class MyGameParser(ModParserBase):
    """游戏Mod解析器
    
    遵循规则P3：使用GamePaths聚合类管理路径
    """

    def _parse_mod(self, mod_path: str, mod_type: ModType = ModType.LOCAL,
                   source: Optional[ModSource] = None) -> Optional[Mod]:
        """解析单个Mod"""
        mod_info_path = os.path.join(mod_path, self.MOD_METADATA_FILE)
        if not os.path.exists(mod_info_path):
            return None

        try:
            import json
            with open(mod_info_path, 'r', encoding='utf-8') as f:
                data = json.load(f)

            original_id = data.get("id", os.path.basename(mod_path))
            mod_id = ModIDUtils.generate_mod_id(original_id, source or ModSource())

            return Mod(
                id=mod_id,
                original_id=original_id,
                name=data.get("name", original_id),
                version=data.get("version", ""),
                path=mod_path,
                mod_type=mod_type,
                source=source or ModSource(),
                depended_modules=data.get("dependencies", []),
            )
        except Exception as e:
            self._logger.error(f"Failed to parse mod: {mod_path}, error: {e}")
            return None


class MyGameAdapter(GameAdapter):
    """游戏适配器
    
    遵循规则P3：使用GamePaths聚合类管理路径
    """

    def get_mod_parser(self, paths: GamePaths,
                       i18n: Optional[I18nProtocol] = None) -> ModParserBase:
        """获取Mod解析器
        
        Args:
            paths: 游戏路径配置（GamePaths聚合类）
            i18n: 国际化管理器（可选）
            
        Returns:
            Mod解析器实例
        """
        return MyGameParser(
            config=self._config,
            paths=paths,
            i18n=i18n
        )

    def launch_game_native(self, manager_collection: ManagerCollectionProtocol) -> Tuple[bool, str]:
        """本地启动游戏
        
        Args:
            manager_collection: 管理者集合
            
        Returns:
            (是否启动成功, 错误信息)
        """
        config_manager = manager_collection.get_config_manager()
        if not config_manager:
            return False, "Config manager not available"

        game_dir = config_manager.get_game_dir_path()
        if not game_dir or not os.path.exists(game_dir):
            return False, "Game directory not found"

        executable = self._find_executable(game_dir)
        if executable:
            try:
                subprocess.Popen([executable], cwd=game_dir)
                return True, ""
            except Exception as e:
                return False, str(e)

        return False, "Executable not found"

    def launch_game_steam(self, manager_collection: ManagerCollectionProtocol) -> Tuple[bool, str]:
        """通过Steam启动游戏
        
        Args:
            manager_collection: 管理者集合
            
        Returns:
            (是否启动成功, 错误信息)
        """
        if not self.game_steam_app_id:
            return False, "Steam App ID not configured"

        steam_uri = f"steam://rungameid/{self.game_steam_app_id}"
        try:
            subprocess.Popen([steam_uri], shell=True)
            return True, ""
        except Exception as e:
            return False, str(e)

    def _find_executable(self, game_dir: str) -> Optional[str]:
        """查找游戏可执行文件"""
        exec_paths = self._get_executable_paths()
        for rel_path in exec_paths:
            full_path = os.path.join(game_dir, rel_path)
            if os.path.exists(full_path):
                return full_path
        return None

    def _get_executable_paths(self) -> List[str]:
        """获取可执行文件路径列表"""
        if self._config and self._config.path_validation:
            return self._config.path_validation.get_executable_paths()
        return []
```

## API 参考

### 核心类型

- `Mod` - Mod数据类
- `ModType` - Mod类型枚举
- `ModIssueStatus` - Mod问题状态
- `GamePaths` - 游戏路径配置类

### 插件基类

- `PluginBase` - 插件基类
- `GameAdapter` - 游戏适配器基类
- `FeaturePlugin` - 功能插件基类
- `ModParserBase` - Mod解析器基类
- `GameDetectorBase` - 游戏检测器基类

### 事件系统

- `PluginEventType` - 事件类型枚举
- `PluginEvent` - 事件数据类
- `PluginEventBus` - 事件总线

### 协议接口

- `ManagerCollectionProtocol` - 管理者集合协议
- `ModManagerProtocol` - Mod管理器协议
- `ConfigManagerProtocol` - 配置管理器协议
- `I18nProtocol` - 国际化管理器协议
- `ThemeManagerProtocol` - 主题管理器协议

## 许可证

AGPL v3 License
