# 从 Godot 开发中提炼的工作方法

[首页](../README.md) · [命令参考](commands.md) · [Agent 速查](for-agents.md)

## 什么时候用 CLI

开发中最容易消耗上下文的环节有三个。定位一段小逻辑时反复读取长脚本，编辑节点时来回核对资源 ID 与路径，验证行为时把每一帧的调试输出交给模型。`gdai` 把重复查询和检验放在本机，模型集中处理设计、判断和少量改动。

| 开发问题 | 推荐操作 | 如何确认 |
| --- | --- | --- |
| 不清楚入口或代码位置 | `project info`、`find`、`script outline` | 按符号读一段，缺上下文时再翻页 |
| 想修改一段独有逻辑 | 直接为脚本制作小补丁 | `check` 加对应的行为测试 |
| 新增一组节点、碰撞体、灯光或控件 | `api` 核对字段，`scene apply` 一次提交 | 预演、读回目标属性，检查差异 |
| 素材增加或引用失效 | `import`、`resource deps`、`animation create` | 加载相应场景并运行几帧 |
| 控件在启动后才生成 | `input list` 配合 `probe` | 查询指定节点的文字、状态或位置 |
| 布局、颜色或动画发生变化 | 同一动作序列执行 `screenshot` 和 `compare` | 先看变化比例，有疑问再看图或录像 |
| 每次都要从日志提取统计数据 | 编写一个工程任务，注册 `task` | 断言关键字段，保留原始日志供追查 |
| 用户正在编辑一个场景 | 用 `editor status` 确认活动场景，使用 `editor set` | 在编辑器检查、撤销或显式保存 |

### 三个容易踩到的坑

1. 引擎进程正常结束时，日志里仍可能存在脚本错误。CLI 同时检查退出码和典型错误前缀，保留少量原文。项目测试应明确给出成功条件和非零失败码。运行若干帧只说明该路径在这段时间内没有报告错误。
2. 场景文件、编辑器当前状态和程序运行中的树对应三个时刻。`scene inspect` 可查已保存的场景，`editor tree` 能看到未保存的编辑器改动，`probe` 能看到运行时创建的节点。根据问题选对观察点可减少无效的反复读取。
3. 固定帧率和物理更新频率可以不同。回放以场景加载完成后的处理帧为序号。验证状态优先用结构化断言。验证画面时再加图像阈值，跨机器比较时尤其要留意字体、抗锯齿和渲染器差异。

## 通用层和项目层

- 命令注册在 [cli.py](../gdai/cli.py)，参数解析和 `schema` 共用同一份定义。Agent 可按命令组查询所需字段。
- [catalog.py](../gdai/catalog.py) 只读文本和目录。简单搜索和脚本定位省去启动 Godot 的开销。
- [core.py](../gdai/core.py) 管理进程、临时文件、诊断、版本检查与替换。每个离线引擎任务使用独立进程，降低前一次运行的状态干扰。大量小操作优先合并为一次 `scene apply`。`check` 对每个脚本启动一次进程，日常可先检查改动文件。
- [assets.py](../gdai/assets.py) 检查操作结构。引擎侧的 [bridge.gd](../gdai/engine/bridge.gd) 使用 Godot 的 [PackedScene](https://docs.godotengine.org/en/stable/classes/class_packedscene.html) 和 [ResourceSaver](https://docs.godotengine.org/en/stable/classes/class_resourcesaver.html) 处理资源。创建节点时设置 owner，序列化后重新加载并检查根名和节点数。这个检查不涵盖所有游戏语义。
- [runtime.py](../gdai/runtime.py) 组织导入、运行、测试和媒体流程，[capture.gd](../gdai/engine/capture.gd) 统一执行场景加载、输入回放与取样。相关引擎选项见 [Godot 命令行指南](https://docs.godotengine.org/en/stable/tutorials/editor/command_line_tutorial.html)。
- [editor.py](../gdai/editor.py) 与 [plugin.gd](../gdai/addon/plugin.gd) 使用工程本地文件传递有限的操作。插件经 [EditorInterface](https://docs.godotengine.org/en/stable/classes/class_editorinterface.html) 取得编辑器状态，经 [EditorUndoRedoManager](https://docs.godotengine.org/en/stable/classes/class_editorundoredomanager.html) 登记可撤销的修改。命令不包含任意脚本求值接口。请把能向该工程写文件的进程视为可信进程。

一个新需求如果能用节点、资源、输入、帧和断言表达，就能复用上述命令。具体关卡、摄影机路径、随机种子和达成条件属于项目脚本。先在 `.gdai.json` 注册脚本。等到多个不同工程都需要同一种操作时，再评估是否加入通用命令。加入前应能用临时工程重现，并写明输入、失败状态、输出上限及副作用。

## 测量工具回传的 token

在仓库根目录运行 [tools/measure.py](../tools/measure.py)。它在临时工程中生成 100 个短函数和一份打印 100 行成功信息的脚本。第一组比较整个源码与读取指定函数的回包。第二组比较**同一次**测试的完整输出与 CLI 摘要。脚本不会修改现有工程。

```sh
python3 tools/measure.py
uv run --no-project --with tiktoken python tools/measure.py
```

第一条无需额外依赖即可比较字节数。第二条临时安装 `tiktoken`，首次可能下载分词表。实际计数在本地执行。下表采用 macOS、Godot 4.8 和 `o200k_base`，包括 JSON 外层字段和末尾换行。

| 要回答的问题 | 原始字节 | 回包字节 | 原始 token | 回包 token | 回传减少 |
| --- | ---: | ---: | ---: | ---: | ---: |
| `value_25` 如何实现 | 3394 | 189 | 1203 | 83 | 93.1% |
| 所有检查是否成功 | 1290 | 98 | 500 | 35 | 93.0% |

这两组数据只比较所列文本，不含工具调用、推理、提示、先前查询和失败重试。若已知精确行号，用现有文本工具截取几行也可能更短。对于只有一行输出的小任务，JSON 元数据有时会增加 token。请按自己的工程、分词器和流程复测，分别统计回传量、总 token、耗时以及验证成功率。
