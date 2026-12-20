# Godot Agent CLI

`gdai` 是给开发者和 AI 编程 Agent 使用的 Godot 4 命令行工具。它可以查工程和引擎 API、批量修改场景、运行测试、回放输入、读取运行时节点、截图、录制和导出。默认只向标准输出写一条 JSON，原始日志按需落盘。

同一套命令可用于 2D、3D 和 UI 工程。工程专有的断言、查询和启动参数放在工程自己的 `.gdai.json` 和脚本中。日常使用无需常驻服务，也无需安装编辑器插件。要操作正在打开的编辑器时再启用插件。

[命令与数据格式](docs/commands.md) · [给 Agent 的简短操作指南](docs/for-agents.md) · [开发经验、取舍和可复现实测](docs/design.md) · [示例文件](examples/) · [批处理和视觉验收](docs/automation.md) · [工作流基准](docs/benchmarks.md)

## 0.6 的批处理能力

一次运行可以回放原始输入、等待界面、断言状态、采样多个时点和截图。另有图集检测、导入检查、脚本关系、按依赖选择测试、参数矩阵、录制校验、性能对比及可复用的工作流。所有命令沿用单条 JSON 和原有退出码。日常验证优先选 `--summary`、`--aggregate`、`--fields`，大文件留在本机。

## 安装

本版在 macOS、Python 3.14、Godot 4.8 官方编辑器上验收。需要 Python 3.10+，Python 运行时仅用标准库。建议使用 Godot 4.8。其他系统和引擎版本请先运行下方测试。截图和录制需要图形环境，MP4 另需支持 H.264 和 AAC 的 FFmpeg。

```sh
git clone https://github.com/AttorneyTao/Godot_agent_cli.git
cd Godot_agent_cli
uv tool install .
gdai doctor
gdai schema scene
```

也可在虚拟环境里执行 `python3 -m pip install .`。免安装时，在仓库根目录用 `python3 -m gdai` 或 `./gdai-dev` 替换 `gdai`。优先用 `--godot` 或环境变量 `GODOT` 指定**可执行文件**。自动检测依次查找 PATH 里的 `godot4`、`godot` 和 macOS 常用目录中的 Godot.app。

```sh
export GODOT="/Applications/Godot.app/Contents/MacOS/Godot"
gdai api Camera3D --search fov
```

只对可信工程调用引擎。读取场景、预演写入也可能执行脚本，运行工程还可能改动用户存档。操作重要资产前请保留版本记录，并先保存编辑器里的修改。

## 两分钟跑通

在本仓库根目录使用已安装的 `gdai`。以下步骤只向新建的临时目录写入工程。

```sh
D=$(mktemp -d)
gdai project init "$D" --name Sandbox --main world.tscn
gdai -p "$D" scene create world.tscn --type Node2D --ops @examples/world.json
gdai -p "$D" scene inspect world.tscn --at Rig --props position
gdai -p "$D" node set world.tscn Rig '{"position":[96,128]}' --dry-run
gdai -p "$D" node set world.tscn Rig '{"position":[96,128]}'
gdai -p "$D" node get world.tscn Rig position

cp examples/smoke.gd examples/summary.gd "$D/"
cp examples/jobs.json "$D/.gdai.json"
gdai -p "$D" check
gdai -p "$D" test all --log "$D/test.log"
gdai -p "$D" task summary
gdai -p "$D" run --frames 10
```

`node get` 应返回 `[96,128]`。`test all` 应报告 `"passed":1`。`task summary` 返回场景文件中每种节点的数量。继续在同一工程创建 3D 和界面场景。

```sh
gdai -p "$D" scene create studio.tscn --type Node3D --ops @examples/spatial.json
gdai -p "$D" scene create panel.tscn --type Control --ops @examples/panel.json
gdai -p "$D" probe --scene panel.tscn --at Panel/Text --props text --frames 5
gdai -p "$D" screenshot "$D/studio.png" --scene studio.tscn
gdai -p "$D" record "$D/panel.mp4" --scene panel.tscn --frames 60
gdai -p "$D" scenario run @examples/scenario.json
gdai -p "$D" probe --scene panel.tscn --at Panel/Text --props text --at-frames 2,8,16
gdai -p "$D" trace --scene panel.tscn --node Panel --props visible --frames 60 --summary
```

## 在已有工程中工作

在包含 `project.godot` 的目录或其子目录运行，或者用 `-p DIR` 指定工程。以下命令覆盖一次常用的查询、修改、验证流程。请替换文件名和节点路径。

| 目的 | 命令 |
| --- | --- |
| 获取入口与文件概况 | `gdai project info` |
| 查找场景，限制返回数量 | `gdai project tree --glob '*.tscn' --limit 8` |
| 定位函数，再读一个函数 | `gdai script outline ui.gd --kind func` 和 `gdai script read ui.gd --symbol _ready` |
| 查当前引擎的属性或方法 | `gdai api Node --member methods --search add_child` |
| 一次执行多个节点操作 | `gdai scene apply ui.tscn @changes.json --dry-run` |
| 检查和运行指定脚本 | `gdai check ui.gd` 和 `gdai test tests/smoke.gd` |
| 检查交互后的状态 | `gdai probe --scene ui.tscn --inputs @inputs.json --at Panel --props visible` |
| 对比两张截图 | `gdai compare before.png after.png --tolerance 0.02 --max-ratio 0.01` |
| 控制已启用插件的编辑器 | `gdai editor status` 和 `gdai editor tree --limit 10` |

`gdai schema` 列出命令，`gdai schema node` 或 `gdai schema 'node set'` 只列相关签名。`gdai COMMAND -h` 提供人读帮助。通用命令不依赖任何游戏目录、角色类、输入名称或测试框架。

## 验收与开发

```sh
python3 -m unittest discover -s tests -v
GDAI_EDITOR=1 GDAI_VISUAL=1 python3 -m unittest discover -s tests -v
uv build --wheel
GDAI_BIN="$(command -v gdai)" GDAI_EDITOR=1 GDAI_VISUAL=1 python3 -m unittest discover -s tests -v
```

默认使用源码入口和临时工程。`GDAI_EDITOR=1` 会启动独立的无界面编辑器，`GDAI_VISUAL=1` 会开渲染窗口并使用 FFmpeg 和 ffprobe。最后一条用于检查已安装版本，需先安装待测 wheel。测试包含 PCK 打包，平台应用导出需要另备对应模板、预设和平台工具。

开发时可用 `uvx ruff check gdai tests tools` 和 `uvx --from gdtoolkit gdformat --check gdai/engine/*.gd gdai/addon/*.gd examples/*.gd`。修改命令时请同步更新命令注册表、示例、文档及真实引擎测试。
