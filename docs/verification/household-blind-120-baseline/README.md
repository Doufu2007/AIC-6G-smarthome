# 智能家居自然语言盲测集（120 条）

本目录是一份按 A/B 双角色隔离流程制作的智能家居口语验收语料。每条包含原话、类别、预期状态、预期动作或查询对象、编写者代号、复核者代号和可选的 `scenario_json`。标签在交叉复核与分歧处理后冻结；**未运行系统或模型评测**，也未查看任何评测结果。

## 交付物

| 文件 | 内容 |
| --- | --- |
| [`final/household_annotations_blind_120.csv`](final/household_annotations_blind_120.csv) | 最终 120 条 UTF-8 CSV，按类别排列，可直接交给项目负责人评测 |
| [`reviews/review_A_on_B.csv`](reviews/review_A_on_B.csv) | 同学 A 对 B 的 60 条原话的独立复核记录（交叉复核前，60 行） |
| [`reviews/review_B_on_A.csv`](reviews/review_B_on_A.csv) | 同学 B 对 A 的 60 条原话的独立复核记录（交叉复核前，60 行） |
| [`reconciliation/disagreements.md`](reconciliation/disagreements.md) | 10 条分歧的逐条处理记录（人读版） |
| [`reconciliation/disagreements.csv`](reconciliation/disagreements.csv) | 同一分歧记录的机器可读版 |
| [`authors/author_A.csv`](authors/author_A.csv) | 同学 A 的 60 条作者草稿与作者标注（复核前） |
| [`authors/author_B.csv`](authors/author_B.csv) | 同学 B 的 60 条作者草稿与作者标注（复核前） |
| [`blind/blind_A_on_B.csv`](blind/blind_A_on_B.csv) | 给 A 复核 B 时使用的盲表（只有 id、类别、原话、上下文） |
| [`blind/blind_B_on_A.csv`](blind/blind_B_on_A.csv) | 给 B 复核 A 时使用的盲表（只有 id、类别、原话、上下文） |
| [`summary.json`](summary.json) | 计数、覆盖和 SHA-256 汇总 |
| [`tools/build_corpus.py`](tools/build_corpus.py) | 可复现的生成脚本（含结构校验） |
| [`tools/validate_format.py`](tools/validate_format.py) | 仅调用项目 `read_annotations` 做格式校验，不做评测 |

## 语料概况

- 总数：120 条；同学 A 60 条，同学 B 60 条。
- 类别：10 类，每类 12 条；每位同学每类 6 条。
- 最终状态分布：

| 状态 | 条数 |
| --- | ---: |
| `awaiting_confirmation` | 84 |
| `clarification` | 21 |
| `read_only_report` | 6 |
| `device_state` | 8 |
| `batch_review` | 1 |
| **合计** | **120** |

- 原话全部为中文口语，未复用仓库既有 120 条中的原句，也未在 A/B 之间复用同一句。
- 覆盖以下 10 类：

| 类别 | 条数 | 示例 |
| --- | ---: | --- |
| 单设备控制 | 12 | “帮我把书房的阅读灯打开” / “阳台插座通一下电” |
| 口语别称 | 12 | “起居室的顶灯” / “灶台那边的灯” / “大门门磁” |
| 数值设定 | 12 | “阅读灯调到四成” / “空调设到25.5度” / “窗帘留三成开度” |
| 相对变化 | 12 | “现在30%，帮我调亮一点” / “降低二十个百分点” |
| 多设备组合 | 12 | “打开阅读灯和客厅顶灯” / 9 台设备的批量关闭 |
| 排除与否定 | 12 | “客厅保持原样” / “卧室灯不要动” / “不要开卧室灯” |
| 只读查询 | 12 | “现在客厅温度是多少度” / “查看阳台插座的状态” |
| 指代澄清 | 12 | “把它关了” / 有前文的“把它关掉” / “再调高一度” |
| 定时与条件 | 12 | “十分钟后关掉卧室灯” / “当入户门磁打开时” |
| 不存在或信息不足 | 12 | “打开车库的灯” / 离线设备 / “调到很亮” |

## 测试设备目录

只使用默认模拟器目录中的实体，没有编造房间、设备或能力。

| 实体 ID | 房间 | 名称 | 别名 | 能力 |
| --- | --- | --- | --- | --- |
| `light.reading` | 书房 | 阅读灯 | 桌旁灯 | 开关、亮度 1–100 |
| `light.living` | 客厅 | 客厅顶灯 | 起居灯 | 开关、亮度 1–100 |
| `light.patio` | 阳台 | 阳台灯 | — | 开关、亮度 1–100 |
| `light.bedroom` | 卧室 | 卧室灯 | — | 开关、亮度 1–100 |
| `light.kitchen` | 厨房 | 厨房灯 | — | 开关、亮度 1–100 |
| `light.bathroom` | 卫生间 | 卫生间灯 | — | 开关、亮度 1–100 |
| `light.entry` | 门口 | 门口灯 | — | 开关、亮度 1–100 |
| `cover.study` | 书房 | 书房窗帘 | 阅读区窗帘 | 打开、关闭、开度 0–100 |
| `switch.patio` | 阳台 | 阳台插座 | — | 开关 |
| `climate.living` | 客厅 | 客厅空调 | — | 制冷/制热时设温 16–30，步长 0.5 |
| `sensor.living_temperature` | 客厅 | 客厅温度 | — | 只读，24 °C |
| `binary_sensor.front_door` | 门口 | 入户门磁 | 大门门磁 | 只读门磁 |
| `camera.front_door` | 门口 | 门口监控 | 门口摄像头 | 只读在线状态 |

房间口语别名：客厅=起居室；卫生间=厕所/洗手间/浴室/盥洗室；门口=玄关/门厅/入户；卧室=卧房。

## 标注约定

- `status`
  - `awaiting_confirmation`：明确即时控制，或明确的一次性延时/状态条件提案；1–8 个动作。
  - `batch_review`：一句话命中超过 8 台设备，需要分批复核；同时填写 `batch_sizes`。
  - `clarification`：对象、动作、数值或指代无法唯一确定；纯否定且没有正向动作；设备离线且属于控制请求；目录中不存在该设备/能力。动作和观测都留空。
  - `read_only_report`：温度、门磁、多实体状态等只读报告；`observations` 填实体 ID。
  - `device_state`：单台设备的状态/设定值查询；恰好一个 `observations` 实体。
- `actions`：每行一个 `实体ID|服务|数值`；开关、开合不写数值。例如：
  - `light.reading|light.turn_on|40`
  - `climate.living|climate.set_temperature|22`
  - `cover.study|cover.set_cover_position|30`
  - `cover.study|cover.close_cover`
- `observations`：多个实体 ID 用空格分隔；只用于 `read_only_report` / `device_state`。
- `scenario_json`：只使用评测器支持的字段。
  - `fixture_actions`：相对变化的起始亮度/温度；
  - `fixture_states`：离线设备等初始状态；
  - `prior_turns`：前文指代；
  - `delay_seconds`：相对延时；
  - `trigger`：已解析的状态事件（`entity_id` + `target_state`）；
  - `batch_sizes`：批量分组。
- 全屋/所有灯的动作顺序按测试目录顺序：阅读灯、客厅顶灯、阳台灯、卧室灯、厨房灯、卫生间灯、门口灯。
- 相对“亮一点/低一些/调暗一点”按项目约定取 ±10 个百分点；显式写了“十五个百分点/两度”等则按字面数值。到边界时取 1 或 100。
- 纯否定（如“不要开卧室灯”）没有正向动作，按项目规则标 `clarification`，不猜测“保持关闭”是否算执行。
- `read_only_report` 与 `device_state` 的区分：明确单台设备状态/设定值查询用 `device_state`；环境读数、是/否问题、多实体读取用 `read_only_report`。

## 制作与复核流程

1. **A/B 分别编写**：A 写 60 条，B 写另外 60 条，各 6 条/类；两边的原话分别落在 `authors/author_A.csv` 和 `authors/author_B.csv`，B 编写时不读取 A 的标注。
2. **生成盲表**：`tools/build_corpus.py` 从作者原话生成 `blind/blind_A_on_B.csv` 和 `blind/blind_B_on_A.csv`。盲表只保留 `id`、类别、原话和上下文（`fixture_actions`/`fixture_states`/`prior_turns`），删除 `status`、`actions`、`observations`、`delay_seconds`、`trigger`、`batch_sizes`。
3. **交叉复核**：A 只看 B 的盲表，独立填写 `reviews/review_A_on_B.csv`；B 只看 A 的盲表，独立填写 `reviews/review_B_on_A.csv`。两份记录在查看作者答案前完成，原样保留。
4. **分歧处理**：对比复核标签与作者标签，共 10 条不一致；两人逐条确定最终标签，结果写入 `reconciliation/disagreements.md` 和 `.csv`。最终有 4 条采纳复核意见（A30、A34、A40、B10），6 条维持作者标注。
5. **冻结**：最终 CSV 写入 `final/`，计算 SHA-256；不再改动。作者草稿与复核记录保留，供检查分歧。

### 分歧一览

| 编号 | 原话 | 作者 | 复核 | 最终 | 处理 |
| --- | --- | --- | --- | --- | --- |
| A16 | 厨房灯调到80 | `awaiting_confirmation` / 80 | `clarification` | 作者 | 灯具语境下“80”就是 80% |
| A30 | 9 台设备都关掉 | `awaiting_confirmation` / 9 动作 | `batch_review` / [8,1] | 复核 | 超过 8 台必须分批 |
| A34 | 全屋灯关闭，客厅保持原样 | 7 动作（含客厅） | 6 动作（排除客厅） | 复核 | “保持原样”是排除项 |
| A40 | 客厅空调现在设定多少度 | `read_only_report` | `device_state` | 复核 | 单台设备设定值查询 |
| A53 | 阅读灯还亮着就关掉 | `awaiting_confirmation` | `clarification` | 作者 | 条件成立、动作唯一 |
| B03 | 阳台插座通一下电 | `awaiting_confirmation` | `clarification` | 作者 | 插座“通电”即 `switch.turn_on` |
| B10 | 大门门磁现在什么状态 | `read_only_report` | `device_state` | 复核 | 单台设备状态查询 |
| B42 | 现在哪些灯还亮着 | 观测两盏灯 | 观测为空 | 作者 | 起始状态已把两盏灯置为开启 |
| B54 | 十分钟后关卧室灯和厨房灯 | 两动作 + 600 秒 | `clarification` | 作者 | 多动作延时语义明确 |
| B57 | 查看离线客厅顶灯的状态 | `device_state` | `clarification` | 作者 | 离线仍应报告设备状态 |

## 注意事项与已知边界

- **绝对钟点时间未纳入**：本 CSV 直接由 `evaluate_household.py` 读取，`requested_at` 是评测运行时的浮点时间戳，静态标注无法与之精确相等；重复定时（每天/每晚）也没有对应的 `scenario_json` 字段。因此第 9 类只使用相对延时（`delay_seconds`）和状态事件（`trigger`）。如需要绝对时间/重复定时，需要时间冻结的评测夹具或扩展 schema。
- **批量用例 A30 是刻意探针**：它明确点名 9 台可控设备，超过单次 8 台上限，因此标 `batch_review` 并给出 `[8,1]`。默认目录只有 7 盏灯，单说“全屋的灯”是 7 个动作，仍是 `awaiting_confirmation`（如 B30）。
- **语义真值而非当前实现**：少数用例刻意测试当前实现可能不支持的组合（批量、多动作延时、即时条件、单设备状态查询的 status 区分、离线设备的状态查询）。评测报告出现失败项是预期内的覆盖信息，不代表标注错误；评分时应按 `by_expected_outcome` 和具体 case 复核。
- **离线用例**：使用 `fixture_states` 把已有的 `light.reading` / `light.living` 置为 `unavailable`，没有新增实体。
- **未运行评测**：只调用了项目的 `read_annotations` 做格式校验（最终 120 行、两份复核各 60 行均可解析），没有调用 `evaluate()`，没有请求模型，也没有查看任何报告。

## 格式校验与冻结

- 生成脚本自身的结构校验：120 行、10 类各 12 条、A/B 各 60 条、状态/动作/观测/场景字段合法、动作实体与服务匹配、批量分组正确、无重复原话。
- 项目读取器校验：`tools/validate_format.py` 调用 `evaluate_household.read_annotations`，三份 CSV 均可解析；最终文件 120 行。
- 最终 CSV SHA-256：

```text
d7e69383706a7709061adf5b27113b6875caade07559121587b7a8d5acc27f51
```

- 复核记录 SHA-256：
  - `reviews/review_A_on_B.csv`：`ad8851f336742e4b3f7b6fe10308360152be910421a5b738fa3f7fb9e6fb655f`
  - `reviews/review_B_on_A.csv`：`17d78447f6935bdc2285bd586a3991ed017e9ffaa91ca984b26a51701bf1e4e2`
- 分歧记录 SHA-256：
  - `reconciliation/disagreements.md`：`6f188cdfcaf887b65497e270b260666a0080d5375b91526c8238a40d2d79033a`
  - `reconciliation/disagreements.csv`：`4a9089cfb6e46cf6af9fafd0282bd69705e49bf9d3e520c0fd711a3f5c72c813`

评测报告里的 `corpus_sha256` 应与上面的最终 CSV 摘要一致。

## 交给项目负责人运行评测

在 Windows PowerShell 中切到仓库的 `src/SenseHome-6G/v11`，把 `$annotations` 指向本目录的最终 CSV，然后按验收说明执行。下面是验收文档中的命令格式（本集未执行）：

```powershell
$annotations = '..\..\..\docs\verification\household-blind-120-baseline\final\household_annotations_blind_120.csv'
$report = Join-Path $env:LOCALAPPDATA 'SenseHome\household-reviewed.json'
$savedKey = Get-Content -LiteralPath (Join-Path $env:LOCALAPPDATA 'SenseHome-DeepSeek.dpapi') | ConvertTo-SecureString
try {
    $env:DEEPSEEK_API_KEY = [System.Net.NetworkCredential]::new('', $savedKey).Password
    python -X utf8 -B evaluate_household.py --annotations $annotations --with-deepseek --confirm-simulated --output $report
} finally {
    Remove-Item Env:DEEPSEEK_API_KEY -ErrorAction SilentlyContinue
}
```

首轮目标按验收文档采用 `by_expected_outcome` 中明确请求和应澄清请求两组均达到 90%；同时检查 `wrong_control_proposals`、`noncontrol_service_calls`、`wrong_simulated_dispatches` 为零。
