# 命令与数据格式

[返回首页](../README.md) · [Agent 速查](for-agents.md) · [设计与实测](design.md)

示例使用 POSIX shell。命令中的大写单词代表待替换的值，方括号表示可选项。参数的最新签名可以通过 `gdai schema` 查询。

新版 [批处理与视觉验收命令](automation.md) 包含多帧查询、原始输入、场景断言、采样、截图拼图、录像、图集、资源导入、增量检查、脚本关系、参数矩阵、性能对比和工作流。用 `gdai schema` 获取完整清单。

## 调用约定

- `gdai version` 返回 CLI 版本。`gdai doctor` 返回 Godot 可执行文件、引擎版本及 FFmpeg 路径。`gdai schema` 列出命令与全局参数，`gdai schema 'scene apply'` 缩小到单个命令。
- `-p DIR` 或 `--project DIR` 选择工程，省略时从当前目录逐级向上找 `project.godot`。`project init` 直接使用它的位置参数。`api`、`compare` 省略 `-p` 时使用临时空工程，其余工程操作在指定工程中执行。
- 场景、资源、脚本相对工程根目录解析，可加 `res://`。节点相对场景根节点，`.` 表示根，`Panel/Title` 表示子节点，不允许向上跳转。`@file`、日志、待比较的图片和输出文件相对终端当前目录解析。
- JSON 参数支持内联 JSON、`@文件名` 或 `-` 从标准输入读取。请用单引号保护含 `$res`、`$type` 的 JSON。`--` 后的参数原样交给 `run`、`test`、`task`、`probe`、`screenshot`、`record` 启动的脚本或游戏。
- `--godot FILE` 优先于 `GODOT`。`--timeout N` 默认对每个子进程或编辑器请求等待 90 秒。`--log PATH` 将引擎与编码器的标准输出和错误输出合并、追加保存。请指定单独的日志文件。
- `--limit N` 默认 30，`--offset N` 从 0 开始。分页响应含 `total`，还有下一页时返回 `next`。将它直接传给下次的 `--offset`。`--pretty` 用于人读，`-h` 输出文本帮助。

默认输出是一行 JSON。先看 `ok` 和进程退出码，再按需读取细节。`exit` 表示子进程状态，`code` 表示 CLI 失败类别。下面是两种示例响应。

```json
{"ok":true,"items":["res://a.gd"],"total":2,"next":1}
```
```json
{"ok":false,"error":"ops[1]: Unknown node: Panel","code":4}
```

| 退出码 | 含义与处理 |
| --- | --- |
| 0 | 命令成功。必要时检查 `warnings` 或 `changed`。 |
| 2 | 参数、JSON、路径、文件冲突或配置问题。检查 `schema` 和文件名。 |
| 3 | 缺少 Godot、FFmpeg、编辑器会话，或无法启动进程。运行 `doctor`。 |
| 4 | 引擎、场景操作、测试、超时或图像阈值失败。检查 `diagnostics`，需要时启用 `--log`。 |
| 5 | 文件版本发生变化。重新读取、核对目标，再生成操作。 |

## 查工程、脚本和 API

```sh
gdai project init DIR --name Sandbox --main world.tscn
gdai project info
gdai project tree --glob '*.tscn' --limit 10
gdai find 'add_child(' --glob '*.gd'
gdai script outline src/ui.gd --kind func
gdai script read src/ui.gd --symbol _ready --limit 16
gdai script read src/ui.gd --start 42 --limit 6
gdai api Camera3D --search fov
gdai api Node --member methods --search add_child --own
gdai api BaseButton --member signals
```

`project init` 只创建最小 `project.godot`，使用 Compatibility 渲染器，`--main` 只设置入口路径，场景另行创建。现有工程文件不会被覆盖。`project info` 读取配置里的原始入口值，可能是 UID。工程扫描跳过隐藏目录、带 `.gdignore` 的目录、嵌套工程、符号链接文件、`.uid` 与 `.import` 旁文件。

`find` 在常见 Godot 文本文件中按字面量匹配，返回文件、行号和最多 200 字符的片段。`script outline` 返回顶层声明的行号、类别与名称。`script read` 按 1 起始行号或唯一顶层符号读取，分页相对所选片段。声明识别使用轻量文本匹配，复杂注解、多行字符串和嵌套类请核对原文。`api` 从 Godot ClassDB 查询属性、方法或信号，`--own` 排除继承成员。它给出引擎类定义，脚本导出的实例属性可用 `node get` 查询。

## 场景与节点

```sh
gdai scene create world.tscn --type Node2D --name World
gdai scene inspect world.tscn --at . --depth 2 --props position visible
gdai scene apply world.tscn @changes.json --dry-run
gdai scene apply world.tscn @changes.json --if-hash HASH
gdai node add world.tscn Node2D Rig --parent . --props '{"position":[40,25]}'
gdai node instance world.tscn piece.tscn Piece --parent Rig
gdai node get world.tscn Rig position rotation_degrees
gdai node set world.tscn Rig '{"rotation_degrees":15}'
gdai node rename world.tscn Rig Mount
gdai node remove world.tscn Mount/Piece
```

`scene create` 的根类型默认 `Node`，名称默认为文件名主体。可用 `--ops @file` 在创建时一起编辑。`scene inspect` 离线实例化已保存场景，`--depth 0` 只看起点，默认深度 64。`--props` 只展示支持的字段。`node get` 省略属性名时列出可查询的属性及类型。

`scene apply` 对一个文件按顺序执行数组里的操作。下例要求场景已有 `Title` 节点和工程资源 `item.tscn`。操作名与字段见 `gdai schema scene`。错误中 `ops[1]` 指第二个操作。

```json
[
  {"op":"add","type":"Node2D","name":"Group","props":{"position":[80,60]}},
  {"op":"instance","scene":"item.tscn","name":"A","parent":"Group"},
  {"op":"set","path":"Group/A","props":{"visible":false}},
  {"op":"rename","path":"Title","name":"Heading"},
  {"op":"remove","path":"Heading"}
]
```

离线场景和资源写入会用 Godot 在临时位置保存并重新加载，再以同目录临时文件替换目标。修改时沿用原文件头的 UID。`--dry-run` 预演后返回当前 `hash` 和候选内容 `preview_hash`，新建时当前值为 `null`。`--if-hash` 使用读取时的 SHA-256 检查旧版本。预演与正式写入之间生成的内部 ID 可能不同。`project init` 也支持预演。新建命令拒绝覆盖已存在的文件。

一次写入只替换一个目标文件。哈希检查降低覆盖风险，无法跨进程锁定编辑器。`remove` 会删除整棵子树，改名和删除不会同步改写脚本内的引用。不能删除根节点、直接修改外部实例的内部节点或离线改写继承场景根。请修改来源场景。保存后检查版本差异和关键属性，尤其是带脚本 setter、特殊布局或信号连接的场景。

## 属性、资源与精灵动画

| 值 | JSON 示例 |
| --- | --- |
| 标量、枚举、字符串、NodePath | `true`、`2`、`0.5`、`"Rig/Focus"` |
| 向量与矩形 | `[12,8]`、`[0,1,2]`、`[0,0,100,80]`，按目标属性类型解码 |
| 颜色 | `"#ff8800"`、`"#ff880080"` 或归一化的 RGBA 数组 |
| 外部资源或脚本 | `{"$res":"res://materials/stone.tres"}` |
| 内嵌资源 | `{"$type":"BoxMesh","props":{"size":[2,1,1]}}` |
| 清除可空对象引用 | `null` |

支持常见基础类型、普通数组和字典。复杂的类型化容器、Transform、Callable 等请交给工程脚本。读回时嵌入资源只给类型，集合最多展示 32 项，深层结构会被截断。读回摘要不适合直接回写。

```sh
gdai resource create surface.tres StandardMaterial3D --props '{"albedo_color":"#cc0022"}'
gdai resource set surface.tres '{"metallic":0.5}'
gdai resource get surface.tres metallic albedo_color
gdai node set studio.tscn Box '{"material_override":{"$res":"surface.tres"}}'
gdai resource deps studio.tscn
gdai node set panel.tscn . '{"script":{"$res":"view.gd"},"volume":0.75}'
```

`resource get` 不带属性时列出可查属性。`resource deps` 查询直接依赖。离线写入限文本格式 `.tscn` 和 `.tres`。绑定脚本时先检查基类、挂载脚本，再设置它暴露的属性。上例要求 `view.gd` 继承适用的节点类型并导出 `volume`。

```sh
gdai import
gdai animation create clips.tres --sheet grid.png --grid 4x2 \
  --clips '{"idle":{"frames":[0,1],"fps":6},"turn":{"frames":[4,5,6,7],"loop":false}}'
gdai node add world.tscn AnimatedSprite2D Preview \
  --props '{"sprite_frames":{"$res":"clips.tres"},"animation":"idle","autoplay":"idle"}'
```

`--grid` 是列数乘行数，图片必须可均分。帧索引从 0 开始，先从左到右，再从上到下。每段动画默认每秒 12 帧，默认循环。生成原生 `SpriteFrames` 与 `AtlasTexture`，保留对原图的引用。

## 导入、检查、运行和扩展

```sh
gdai import --timeout 240
gdai check
gdai check src/a.gd src/b.gd
gdai run --scene panel.tscn --frames 120 --fps 60 --display
gdai test tests/smoke.gd -- --seed 7
gdai test list
gdai test all --log /tmp/tests.log
gdai task list
gdai task summary
```

`import` 等待编辑器完成导入，可能更新工程缓存和资源旁文件。新工程依赖导入素材或全局脚本类时先运行它。`check` 单独对指定的或扫描出的所有 GDScript 执行 `--check-only`，返回检查数量，遇错即停。它不运行测试，也不编译 C#。`run` 默认无界面、固定每秒 60 帧，运行至多 120 帧。可用 `--display` 选用真实显示设备。

`test` 和 `task` 都可以接受项目里的 `.gd` 入口脚本，或者读取工程根目录下面这样的 `.gdai.json`。脚本通常继承 `SceneTree`，用 `OS.get_cmdline_user_args()` 读取参数。参见可运行的 [smoke.gd](../examples/smoke.gd)、[summary.gd](../examples/summary.gd) 与 [jobs.json](../examples/jobs.json)。

```json
{
  "tests": {
    "smoke": {"script":"smoke.gd","args":["res://world.tscn"],"fps":60,"display":false}
  },
  "tasks": {
    "summary": {"script":"summary.gd","args":["res://world.tscn"]}
  }
}
```

- 只有 `script` 必填。`args` 是字符串数组，命令行 `--` 之后的参数追加到末尾。配置的 `fps` 优先于命令行，任一侧启用 `display` 就会使用显示设备。`list` 是保留名称，测试还保留 `all`。
- `test all` 按配置顺序执行，每项使用独立的引擎进程，某项失败就停止。需要参数矩阵、关联选择或结构化指标时见[扩展用法](automation.md)。测试成功时调用 `quit(0)`，失败时用非零状态退出。以 `PASS` 开头的行只计数，不要求一定打印。`passed` 是成功的脚本数，`passes` 是某个脚本输出的 PASS 行数。
- 即使退出码为 0，日志中行首出现 `SCRIPT ERROR`、`ERROR`、`FATAL`、`FAIL`、`FAILED`、`Parse Error` 或 `Shader error` 也判失败。项目普通消息应避开这些前缀。失败时保留有限诊断，详细上下文查日志。
- `task` 额外要求一行 `GDAI_RESULT ` 加合法 JSON。取最后一条，JSON 最长 8192 字符。将业务统计放在这个结果中，其他输出只进日志。下例可保存为 `query.gd`，用 `gdai task query.gd -- one two` 检查传参。

```gdscript
extends SceneTree

func _initialize():
    var args = OS.get_cmdline_user_args()
    print("GDAI_RESULT ", JSON.stringify({"count": args.size()}))
    quit(0)
```

## 回放输入、读取运行时与画面回归

```sh
gdai input list --search accept
gdai probe --scene panel.tscn --frames 20 --inputs @events.json --at Panel/Text --props text
gdai screenshot after.png --scene panel.tscn --frames 20 --inputs @events.json
gdai compare reference.png after.png --tolerance 0.02 --max-ratio 0.01
gdai record clip.mp4 --scene panel.tscn --frames 120 --fps 60 --inputs @events.json
```

`events.json` 使用工程 InputMap 中的动作名，按下与释放各写一次。示例界面只有在脚本响应相应动作时才会改变。

```json
[
  {"frame":1,"action":"ui_accept","pressed":true},
  {"frame":3,"action":"ui_accept","pressed":false}
]
```

`input list` 列出引擎加载的输入映射，运行时才注册的动作可能不在其中。`probe`、`screenshot` 和 `record` 每次重新启动一个场景，未指定 `--scene` 时使用主场景。帧从场景切换完成后开始计数，范围为 `0` 到 `--frames` 减一。同一帧按数组顺序注入事件，动作类型使用 `InputEventAction`。原始键鼠和手柄输入可按[事件格式](automation.md#输入)直接描述。临时脚本替换默认主循环，使用自定义 MainLoop 的工程请用自身入口验证。

- `probe` 默认无界面，读取经过指定帧数后当前场景的节点。可带 `--at`、`--depth`、`--props`、`--display`，支持查询脚本运行时字段。无界面模式在下一次 `process_frame` 到达时取样，显示模式在绘制后取样。若查询触发脚本 getter，仍会运行其逻辑。
- `probe` 和 `screenshot` 默认 30 帧，`record` 默认 300 帧。默认每秒 60 帧。截图取最后一帧，需要 PNG 后缀。录制使用 Godot MovieWriter。AVI 保留原始引擎启动帧，MP4 按本版实测裁去两个启动帧，经 FFmpeg 编码。长录像请预留临时 AVI 空间并调大超时。
- `compare` 要求图片尺寸一致。分别比较 RGBA，以最大通道差严格大于 `--tolerance` 的像素为变化像素，默认容差为 0。返回 `pixels_changed`、`ratio` 与 `peak`。两个阈值的范围均为 0 到 1。指定 `--max-ratio` 后，比例超过阈值时退出 4。
- 固定帧率不会自动固定随机种子、系统时间、网络响应、平台字体或 GPU 渲染结果。做基准对比时请在项目脚本里提供可复现的初始状态，使用一致的渲染环境。

## 导出

```sh
gdai export 'Test Pack' builds/game.pck
gdai export 'Linux' builds/game.x86_64 --mode release --timeout 300
gdai export 'Linux' builds/debug.x86_64 --mode debug
```

预设名称须与工程的 `export_presets.cfg` 完全匹配。默认 `--mode pack`，平台程序使用 `release` 或 `debug`，需自行准备对应导出模板及目标平台环境。截图、录像与导出都拒绝覆盖现有主输出文件，显式加 `--force` 可放行。平台导出可能同时生成多个文件，请使用单独的输出目录。

## 正在运行的编辑器

先执行 `gdai editor install`，它把 `plugin.cfg`、`plugin.gd` 和 `values.gd` 放进工程的 `addons/gdai/`。内容一致时可重复执行，遇到不同内容就拒绝覆盖。接着在 Godot 的“项目设置 → 插件”中启用 GDAI。仅控制信任的本地工程，避免同一工程打开多个编辑器实例。

```sh
gdai editor status
gdai editor open world.tscn
gdai editor tree --limit 8
gdai editor select Rig
gdai editor selected
gdai editor set Rig '{"position":[84,128]}'
gdai editor save
gdai editor play
gdai editor stop
```

`status` 返回当前场景、播放状态及进程号。`open`、`play`、`stop` 返回已请求的操作，可再用 `status` 确认。`tree` 和 `selected` 返回节点相对路径及类型。`set` 将普通属性改动登记到编辑器撤销历史，禁止修改脚本、对象引用和外部场景实例的内部节点。它不会主动保存。`save` 保存当前场景的所有待保存改动，包括开发者自己的修改。

插件轮询 `.godot/gdai/`，请求带会话标识和截止时间。它不开放网络端口，同一目录的写权限仍然重要。遇到超时先在编辑器中核对状态。若有模态窗口或断点，请先处理。升级或移除时，先禁用插件并检查本地改动，再移走对应插件目录。需要升级时重新执行安装和启用步骤。
