# 批处理、采样与视觉验收

[首页](../README.md) · [基础命令](commands.md) · [实测](benchmarks.md)

所有示例使用可信的 Godot 4 工程。输入回放能触发真实的程序逻辑和存档写入。一次性检查和长时间测试建议使用独立的工程副本。CLI 不要求在工程里安装插件。JSON 参数可写为内联文本、`@文件` 或 `-`。命令签名由 `gdai schema` 和参数解析器共同生成。

## 先控制回包

`--fields name,total` 只投影成功结果的顶层字段并保留 `ok`。`--max-items` 是 `--limit` 的别名，用于有分页的结果。`--max-bytes 512` 限定标准输出的 UTF-8 字节数，包含末尾换行，最小 64，会使 `--pretty` 失效。过大时保留状态和能装下的字段，以 `truncated:true` 提示。单项过大时可放宽预算。退出码与原结果一致。

`--save-result result.json` 保存过滤前的成功回包，不覆盖原文件，仍遵守命令分页。`--diff @result.json` 仅回传改变的顶层字段和 `removed`。大批数据优先用 `--raw` 或 `--report`，底层子进程日志用 `--log`。相对输出路径从执行命令的目录解析。

## 输入

`probe`、`trace`、`capture`、`profile`、`screenshot`、`record` 共用 `--inputs`。每个事件有一个从零开始的处理帧序号，同帧按列表顺序发送。位置为视口逻辑坐标，缩放窗口时不要直接用桌面像素。下列示例展示可用的事件形式。

```json
[
  {"frame":0,"action":"ui_accept","pressed":true},
  {"frame":1,"action":"ui_accept","pressed":false},
  {"frame":2,"key":"Ctrl+1"},
  {"frame":3,"key":"Space","pressed":true},
  {"frame":6,"key":"Space","pressed":false},
  {"frame":9,"motion":[50,60]},
  {"frame":10,"click":[50,60],"button":"right"},
  {"frame":11,"click_node":"Menu/Start"},
  {"frame":13,"drag":[[10,10],[180,80]],"duration":8},
  {"frame":24,"wheel":-2,"position":[100,50]},
  {"frame":26,"joy_button":0,"device":0},
  {"frame":28,"joy_axis":0,"value":0.5}
]
```

按键、点击、手柄按钮默认同帧按下及释放。轮询型脚本需分帧设置 `pressed`。动作事件须显式提供布尔值。支持 Ctrl、Alt、Shift、Meta 等修饰键。节点点击取可见 Control 中心。鼠标事件直接进入视口，适用于 `_input`、GUI 和 `_unhandled_input`，不移动系统指针。离屏模式下所有事件都直接发往子视口，读取全局硬件状态的游戏需要项目驱动。

## 一次启动，连续验证

```sh
gdai scenario run @examples/scenario.json
gdai probe --at Panel/Text --props text,position.x --at-frames 1,5,30
gdai trace --node Actor --props 'position,state,stats.items[0].value' --frames 600 --every 2 --summary --raw trace.jsonl
gdai trace --source @series.json --summary --jump 30 --rapid 4
```

[示例场景计划](../examples/scenario.json) 配合首页创建的 panel.tscn 使用。计划可选 `scene`、`fps`、`resolution`（如 1280x720）、`display`、`stop_on_failure`（默认 true）、`failure_screenshot` 和必填的 `steps`。截图步骤或失败截图会启用图形模式。步骤中的事件省略 frame。输入注入后按需等待至少一帧，让游戏处理延迟调用或刷新画面。

| 步骤示例 | 含义 |
| --- | --- |
| `{"wait_frames":10}` | 推进 10 个处理帧 |
| `{"key":"Enter"}` | 注入事件，沿用上文的事件格式 |
| `{"wait_until":{"node":"Panel","property":"visible","equals":true,"timeout":120}}` | 最多等待 120 帧，支持延后生成的节点 |
| `{"assert":{"property":"level","gte":1}}` | 检查当前位置，可用 equals、not_equals、gt、lt、gte、lte、near。near 可加 tolerance，默认 0.001 |
| `{"assert_delta":{"property":"position","frames":2,"near":[2,0]}}` | 验证数字或向量在两帧间的增量 |
| `{"read":{"node":"Panel","props":["visible","size"]}}` | 读取一组字段，node 默认根节点 |
| `{"sample":{"props":["position"],"frames":30,"every":5}}` | 每 5 帧记录一次，首列为已完成帧数 |
| `{"repeat":3,"steps":[{"wait_frames":1}]}` | 展开为有限步骤，最多 8 层、2 万步、100 万帧 |
| `{"screenshot":"detail.png"}` | 保存当前已绘制画面，首帧前调用会先推进 1 帧 |

计划的截图位于 `--out-dir` 下，默认当前目录。失败退出 4，返回展开后的步骤编号、帧号、预期值、实际值和最多 8 个错误。已完成步骤的副作用会保留。分帧查询的 `--at-frames` 是从 1 开始的已完成帧数，须严格递增。它与事件索引相差 1。多帧查询和 trace 支持节点字段、点分属性、普通数组下标和字典字符串键。读取可能调用 getter，不执行用户提供的表达式。

trace 的 `--raw` 保存 CSV 或 JSONL，`--summary` 省略明细。可传 `{"fields":["frame","x"],"rows":[[1,0],[2,4]]}` 或含有这种 result 的 task 回包。汇总包含变化次数、连续不变样本数、最长持续区间、数值统计与分位数、首尾差、最大单步变化。向量按欧氏距离统计跳变。`--jump` 是相邻采样的差值阈值。`--rapid` 默认 5 帧，短间隔内 A 到 B 再回 A 计为一次振荡。重复项、异常项仅返回有限的示例。稀疏采样只能反映观测到的变化。

## 画面和录像

```sh
gdai screenshot detail.png --node Panel --padding 12 --scale 2
gdai screenshot area.png --rect 100,100,400,200
gdai capture sheet --frames 0,6,12,18,24,30 --columns 3 --width 960 --output poses.png
gdai capture keyframes --frames 300 --threshold 0.08 --max-images 8 --output keys.png
gdai capture sheet --video run.mp4 --frames 0,10,20 --output movie.png
gdai compare a.png b.png --regions --diff-image diff.png --max-ratio 0.01
gdai record run.mp4 --backend offscreen --resolution 1280x720 --frames 180 --fps 60 --segment-frames 60 --retries 1 --verify --preview preview.png
```

节点裁切支持 Control 和有 get_rect 的二维绘制节点。自绘区域、3D 投影和特效延伸部分可改用视口像素矩形。拼图帧号从 0 开始。关键帧模式的 frames 表示总帧数，场景用 48×27 缩略图对上一个入选画面计算 RGB 平均绝对差，已有视频用 FFmpeg 场景变化得分，阈值不直接等价。单次拼图最多 256 张。差异定位按 16×16 网格合并相邻变化区，返回实际变化像素的包围盒，区域内可能有未变化像素。

默认录制保留 Godot MovieWriter 的音轨。offscreen 使用 SubViewport、主动渲染和 FFmpeg 输出静音 MP4，仍需图形环境，默认 1280×720。子视口无法保证和依赖主窗口、current_scene、摄像机或 OS 焦点的场景完全一致。分段采用连续模拟、分块写入临时 MJPEG、合并后统一编码。失败重试从第 1 帧重跑，最长 10 次重试，无跨进程断点续传。`--verify` 需要 ffprobe 和 FFmpeg，校验时长与帧数，同时列出黑场和画面停滞的起始时刻。静止菜单也会触发提示。原生 AVI 保留启动帧，按最少请求帧数检查。输出文件已存在时需 `--force`。

## 图集和导入

```sh
gdai import
gdai atlas inspect sprites.png --grid 6x4
gdai atlas detect sprites.png --alpha 0.5 --output regions.json
gdai atlas validate sprites.png --regions @regions.json
gdai atlas preview sprites.png --bounds --anchors --output preview.png
gdai animation create clips.tres --sheet sprites.png --regions @regions.json --anchor custom
gdai import inspect art/
gdai import validate art/
gdai import set 'art/*.png' --mipmaps true
gdai import reimport art/item.png
```

未传 `-p` 时 atlas 的普通文件路径从终端目录解析。检测算法先按完全透明的横向间隙分行，再按纵向间隙分列。Alpha 严格大于阈值的像素计入包围盒。断开的部件和接触的物体可能被分开或合并。可手工提供 `[[x,y,w,h],...]`，或使用带 `rect`、绝对像素坐标 `anchor` 的记录。验证空帧、重叠、触碰内部网格线、尺寸偏离中位数 50% 以上等问题，有问题退出 4。触线是供检查的信号。输出 manifest 不分页，生成 SpriteFrames 支持 center、bottom-center 和 custom，通过 AtlasTexture 的边距对齐公共锚点。省略 clips 时顺序生成 default。

导入检查读取 .import 设置和实际加载的资源。纹理还会读取原图尺寸、格式、透明信息和实际 Mipmap 层数，音频与字体分别报告时长与字体名，其他资源验证加载和类型。只在显式指定文件或目录时执行 set 或 reimport。它们备份并移走匹配的选中资源缓存及其校验文件，再调用 Godot 工程级导入，其他过期资源也可能刷新。遇到导入进程失败会尝试恢复配置和缺失的缓存文件。退出前检查实际资源，验证错误时不保证全工程回滚。操作前请保留原文件。

## 代码关系、检查和测试

```sh
gdai script locate move
gdai script refs move --file actor.gd
gdai script callers move
gdai script callees move
gdai script inheritance actor.gd
gdai script context actor.gd --symbol move --depth 2
gdai script read actor.gd --symbols move,stop
gdai project snapshot
gdai check --changed
gdai check --affected --since HEAD
gdai test --affected
gdai test simulation --matrix '{"seed":[1,2,3],"speed":[1,2]}' --repeat 2 --aggregate --report cases.json
gdai test simulation --matrix '{"seed":[1,2,3],"speed":[1,2]}' --repeat 2 --case 4
gdai workflow verify
```

静态索引按名称返回候选定义、引用、调用和继承链，context 追踪下游调用。动态分派、重载、多行字符串和内嵌类可能导致漏报或误报。批量读取共享文件哈希，按符号分页。快照存放在工程的 .godot/gdai/snapshot.json，内容为文件哈希。默认优先使用已有快照，否则使用 Git HEAD，包括未跟踪文件。可用 `--since snapshot` 或明确的 Git 基线。快照不会自动前移。

`--changed` 只选择改动的文件，`--affected` 经静态 extends、类名、preload、字面量 load、场景与资源引用反查依赖。检测到动态加载、全局配置、Autoload 来源变动或删除时保守地全量执行，回包带 fallback。增量检查只适合快速迭代。发版前仍需完整检查和测试。

测试的 `depends` 接受工程相对路径或 glob。已有变更且未声明依赖的测试会在 affected 模式下继续执行。矩阵按 JSON 字段顺序计算笛卡尔积，传给脚本的用户参数是 `--字段名 值`，引擎设置变化需要脚本自行处理。每次启动独立进程，最多 10000 次。普通 test 保持首次失败即停止，矩阵会收集失败编号和首例诊断，退出 4。脚本可以主动打印 `GDAI_RESULT` 加一行 JSON 对象，单次测试保留 result，聚合模式按脚本汇总顶层数值指标。

参考 [verify.json](../examples/verify.json) 的 workflows，将所需字段并入工程 .gdai.json，示例计划文件复制至工程根目录。workflow 的 cmd 为命令名称，args 为字符串列表。按顺序执行，首项错误会返回 workflow_step。此入口不调用 Shell。每个检查、测试或取样仍按各自规则启动引擎。需要保持游戏状态时使用同一个 scenario。

## 真实性能

```sh
gdai profile --display --warmup 120 --frames 600 --output before.json
gdai profile --display --warmup 120 --frames 600 --output after.json
gdai profile compare before.json after.json --threshold 0.10
```

性能采样禁用垂直同步，不指定固定帧率。统计处理帧间隔、物理耗时、静态内存、节点数和绘制调用。Godot 的部分监视器低频刷新，短测试可能出现零值。无窗口模式适合逻辑测试，渲染成本应使用 display。比较相同模式的报告，P95 增幅超过阈值时退出 4，只返回退化项。重复测量时固定场景、输入、硬件、启动状态和窗口尺寸。
