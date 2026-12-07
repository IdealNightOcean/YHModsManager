# Mod 身份和来源（SDK 2）

## 数据职责

| 字段 | 用途 |
| --- | --- |
| Mod.identity.key | 插件选择的稳定游戏身份，可由多个字符串组成，不要求存在 info 文件。 |
| Mod.original_id | 游戏逻辑引用名，用于原生配置与默认依赖引用，不保证实例唯一。 |
| Mod.source | 结构化来源：type、provider、item_id。 |
| Mod.id | 由身份键和完整来源确定性生成的 mod-v2 内部 ID，不含来源后缀。 |
| Mod.mod_type | 游戏/UI 分类，不作为来源判据。 |

~~~python
from yh_mods_manager_sdk import Mod, ModIdentity, ModSource

source = ModSource(type="workshop", provider="steam", item_id="3384188692")
identity = ModIdentity(key=("acs-v2", "QFWDModeifiers", "id", "3384188692"))
mod = Mod(id=identity.to_mod_id(source), original_id="QFWDModeifiers",
          name="MOD版修改器", identity=identity, source=source)
~~~

来源可扩展到其他平台或仓库，例如 ModSource("repository", "custom", "package-name")。
只有 source.is_steam_workshop 为真的项目进入 Steam 查询和链接流程。
内部 ID 使用规范化字段的 SHA-256 摘要；编码是实现细节，不得从中提取来源或原生 ID。
完整来源参与身份，因此不同平台的同号作品、本地副本和工坊副本能同时存在。

## 解析接口

_parse_mod(mod_path, mod_type=ModType.LOCAL, source=None) 接收扫描器给出的来源，
并原样传给 Mod。内置游戏内容由插件设置 ModSource("builtin", "game")。

插件可设置 Mod.identity 或覆盖 get_mod_identity(mod)，默认使用 original_id 作为身份键。
_add_mod() 在去重之前统一生成内部 ID；自定义扫描器也应通过该方法收集条目。
路径和发行版本不会自动加入身份，插件按游戏规则定义稳定性与大小写规范。

reference_ids=None 使用 original_id 作为依赖引用名；显式元组可替换或增加精确引用。
依赖引用匹配继续遵循 case_sensitive_id，来源优先级直接读取 source。

## 分享格式

方案固定使用 format_version=2，mod_order 每个记录包含：

~~~json
{
  "id": "mod-v2:摘要",
  "name": "MOD版修改器",
  "original_id": "QFWDModeifiers",
  "identity": {"key": ["acs-v2", "QFWDModeifiers", "id", "3384188692"]},
  "source": {"type": "workshop", "provider": "steam", "item_id": "3384188692"},
  "version": "1.2"
}
~~~

配置导入优先通过内部 ID 匹配已安装项目。缺少精确匹配时，先查找相同游戏身份的候选项，再按游戏的大小写规则查找相同原始 ID 的候选项。
导入窗口显示双方的来源和版本。完整身份一致且可唯一对应的候选项会预选，仅原始 ID 一致或有多个候选时由用户选择。确认后，替代项沿用原加载位置。
版本字段可选，缺少版本的格式 2 文件仍可导入，导入窗口将其显示为未知。
缺失 Mod 对话框读取方案中的名称和来源，复制内容也包含平台和项目 ID。
方案包含清单与顺序，不包含 Mod 本体。

## 版本边界

SDK 和游戏插件 API 主版本为 2，游戏插件清单声明 sdk_major: 2。
不支持来源后缀、扁平 workshop_id、旧身份别名或旧方案格式，不提供迁移分支。
原生游戏配置的读写格式由游戏插件负责，不受管理器方案版本影响。

现有不支持的方案文件会被跳过并保留；没有可加载方案时创建新名称的空方案。
用户需要重新建立方案、设置启用列表并重新导出。旧 ID 对应的标签与备注不做匹配迁移。

## 验证

主程序测试覆盖来源区分、确定性 ID、依赖引用、方案往返、旧格式拒绝及缺失提示。
插件测试覆盖各游戏解析器的本地、工坊和内置来源，以及修仙同名修改器的独立启用。
