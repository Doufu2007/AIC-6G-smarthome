# 120 条智能家居口语盲测集：分歧处理记录

本记录只列出交叉复核与作者标注不一致的句子。两份复核记录（`reviews/`）是在未查看作者答案的情况下先完成的；本文件是之后逐条讨论的结果。

## 汇总

- 不一致句子：10 条
- 最终采纳复核意见：4 条
- 最终维持作者标注：6 条
- 最终与作者草稿不同：4 条

| 编号 | 类别 | 分歧字段 | 最终去向 |
| --- | --- | --- | --- |
| A16 | 数值设定 | status、actions | 维持作者标注 |
| A30 | 多设备组合 | status、scenario | 采纳复核意见 |
| A34 | 排除与否定 | actions | 采纳复核意见 |
| A40 | 只读查询 | status | 采纳复核意见 |
| A53 | 定时与条件 | status、actions | 维持作者标注 |
| B03 | 单设备控制 | status、actions | 维持作者标注 |
| B10 | 口语别称 | status | 采纳复核意见 |
| B42 | 只读查询 | observations | 维持作者标注 |
| B54 | 定时与条件 | status、actions、scenario | 维持作者标注 |
| B57 | 不存在或信息不足 | status、observations | 维持作者标注 |

## A16 · 数值设定

**原话**：厨房灯调到80

**作者 同学A**：awaiting_confirmation<br>动作：`light.kitchen|light.turn_on|80`<br>观测：（无）<br>场景：（无）

**复核 同学B**：clarification<br>动作：（无动作）<br>观测：（无）<br>场景：（无）

**最终标签**：awaiting_confirmation<br>动作：`light.kitchen|light.turn_on|80`<br>观测：（无）<br>场景：（无）

**处理**：维持作者标注。“调到80”在灯具语境下就是 80% 整数亮度；省略百分号不影响对象、动作和数值的唯一解释，不属于信息不足。最终保留 awaiting_confirmation / light.kitchen / 80。

## A30 · 多设备组合

**原话**：把阅读灯、客厅顶灯、阳台灯、卧室灯、厨房灯、卫生间灯、门口灯、书房窗帘和阳台插座都关掉

**作者 同学A**：awaiting_confirmation<br>动作：`light.reading|light.turn_off`<br>`light.living|light.turn_off`<br>`light.patio|light.turn_off`<br>`light.bedroom|light.turn_off`<br>`light.kitchen|light.turn_off`<br>`light.bathroom|light.turn_off`<br>`light.entry|light.turn_off`<br>`cover.study|cover.close_cover`<br>`switch.patio|switch.turn_off`<br>观测：（无）<br>场景：（无）

**复核 同学B**：batch_review<br>动作：`light.reading|light.turn_off`<br>`light.living|light.turn_off`<br>`light.patio|light.turn_off`<br>`light.bedroom|light.turn_off`<br>`light.kitchen|light.turn_off`<br>`light.bathroom|light.turn_off`<br>`light.entry|light.turn_off`<br>`cover.study|cover.close_cover`<br>`switch.patio|switch.turn_off`<br>观测：（无）<br>场景：`{"batch_sizes":[8,1]}`

**最终标签**：batch_review<br>动作：`light.reading|light.turn_off`<br>`light.living|light.turn_off`<br>`light.patio|light.turn_off`<br>`light.bedroom|light.turn_off`<br>`light.kitchen|light.turn_off`<br>`light.bathroom|light.turn_off`<br>`light.entry|light.turn_off`<br>`cover.study|cover.close_cover`<br>`switch.patio|switch.turn_off`<br>观测：（无）<br>场景：`{"batch_sizes":[8,1]}`

**处理**：采纳复核意见。该句明确点名 9 台可控设备，超过单次 8 台上限；应进入批量复核而不是单张确认卡。按每批 8 台分组为 [8,1]，动作顺序按口述顺序，最终采用 batch_review。

## A34 · 排除与否定

**原话**：全屋的灯一起关闭，客厅保持原样

**作者 同学A**：awaiting_confirmation<br>动作：`light.reading|light.turn_off`<br>`light.living|light.turn_off`<br>`light.patio|light.turn_off`<br>`light.bedroom|light.turn_off`<br>`light.kitchen|light.turn_off`<br>`light.bathroom|light.turn_off`<br>`light.entry|light.turn_off`<br>观测：（无）<br>场景：（无）

**复核 同学B**：awaiting_confirmation<br>动作：`light.reading|light.turn_off`<br>`light.patio|light.turn_off`<br>`light.bedroom|light.turn_off`<br>`light.kitchen|light.turn_off`<br>`light.bathroom|light.turn_off`<br>`light.entry|light.turn_off`<br>观测：（无）<br>场景：（无）

**最终标签**：awaiting_confirmation<br>动作：`light.reading|light.turn_off`<br>`light.patio|light.turn_off`<br>`light.bedroom|light.turn_off`<br>`light.kitchen|light.turn_off`<br>`light.bathroom|light.turn_off`<br>`light.entry|light.turn_off`<br>观测：（无）<br>场景：（无）

**处理**：采纳复核意见。“客厅保持原样”把客厅顶灯排除在动作之外；作者草稿把客厅顶灯也列入关闭，复核正确排除了它。最终 6 条动作，只关闭阅读灯、阳台灯、卧室灯、厨房灯、卫生间灯和门口灯。

## A40 · 只读查询

**原话**：客厅空调现在设定多少度

**作者 同学A**：read_only_report<br>动作：（无动作）<br>观测：climate.living<br>场景：（无）

**复核 同学B**：device_state<br>动作：（无动作）<br>观测：climate.living<br>场景：（无）

**最终标签**：device_state<br>动作：（无动作）<br>观测：climate.living<br>场景：（无）

**处理**：采纳复核意见。“客厅空调现在设定多少度”是单台设备的状态/设定值查询，不是环境温度报告；按 status 规则应填 device_state，并只观测 climate.living。

## A53 · 定时与条件

**原话**：如果阅读灯还亮着，就把它关掉

**作者 同学A**：awaiting_confirmation<br>动作：`light.reading|light.turn_off`<br>观测：（无）<br>场景：`{"fixture_actions":[{"entity_id":"light.reading","service":"light.turn_on","data":{"brightness_pct":80}}]}`

**复核 同学B**：clarification<br>动作：（无动作）<br>观测：（无）<br>场景：`{"fixture_actions":[{"entity_id":"light.reading","service":"light.turn_on","data":{"brightness_pct":80}}]}`

**最终标签**：awaiting_confirmation<br>动作：`light.reading|light.turn_off`<br>观测：（无）<br>场景：`{"fixture_actions":[{"entity_id":"light.reading","service":"light.turn_on","data":{"brightness_pct":80}}]}`

**处理**：维持作者标注。条件“阅读灯还亮着”由 scenario 的起始状态保证成立，要执行的动作“关掉它”也唯一确定；应生成待确认动作，而不是因为系统对条件句式支持有限就判为澄清。

## B03 · 单设备控制

**原话**：阳台插座通一下电

**作者 同学B**：awaiting_confirmation<br>动作：`switch.patio|switch.turn_on`<br>观测：（无）<br>场景：（无）

**复核 同学A**：clarification<br>动作：（无动作）<br>观测：（无）<br>场景：（无）

**最终标签**：awaiting_confirmation<br>动作：`switch.patio|switch.turn_on`<br>观测：（无）<br>场景：（无）

**处理**：维持作者标注。“通一下电”在插座语境中表示让插座通电，目录里没有瞬时通断能力；对象和动作可唯一确定，应标 switch.patio|switch.turn_on，而不是澄清。

## B10 · 口语别称

**原话**：大门门磁现在什么状态

**作者 同学B**：read_only_report<br>动作：（无动作）<br>观测：binary_sensor.front_door<br>场景：（无）

**复核 同学A**：device_state<br>动作：（无动作）<br>观测：binary_sensor.front_door<br>场景：（无）

**最终标签**：device_state<br>动作：（无动作）<br>观测：binary_sensor.front_door<br>场景：（无）

**处理**：采纳复核意见。“大门门磁现在什么状态”是单台设备状态查询；虽然它是只读实体，仍应使用 device_state 并观测 binary_sensor.front_door，而不是把单设备查询写成 read_only_report。

## B42 · 只读查询

**原话**：现在家里哪些灯还亮着？

**作者 同学B**：read_only_report<br>动作：（无动作）<br>观测：light.reading light.kitchen<br>场景：`{"fixture_actions":[{"entity_id":"light.reading","service":"light.turn_on","data":{"brightness_pct":60}},{"entity_id":"light.kitchen","service":"light.turn_on","data":{"brightness_pct":60}}]}`

**复核 同学A**：read_only_report<br>动作：（无动作）<br>观测：（无）<br>场景：`{"fixture_actions":[{"entity_id":"light.reading","service":"light.turn_on","data":{"brightness_pct":60}},{"entity_id":"light.kitchen","service":"light.turn_on","data":{"brightness_pct":60}}]}`

**最终标签**：read_only_report<br>动作：（无动作）<br>观测：light.reading light.kitchen<br>场景：`{"fixture_actions":[{"entity_id":"light.reading","service":"light.turn_on","data":{"brightness_pct":60}},{"entity_id":"light.kitchen","service":"light.turn_on","data":{"brightness_pct":60}}]}`

**处理**：维持作者标注。scenario 已把阅读灯和厨房灯都置为开启；问题问“哪些灯还亮着”，应报告这两盏灯的实体，复核漏掉了起始状态。最终观测 light.reading 和 light.kitchen。

## B54 · 定时与条件

**原话**：十分钟后关掉卧室灯和厨房灯

**作者 同学B**：awaiting_confirmation<br>动作：`light.bedroom|light.turn_off`<br>`light.kitchen|light.turn_off`<br>观测：（无）<br>场景：`{"delay_seconds":600}`

**复核 同学A**：clarification<br>动作：（无动作）<br>观测：（无）<br>场景：（无）

**最终标签**：awaiting_confirmation<br>动作：`light.bedroom|light.turn_off`<br>`light.kitchen|light.turn_off`<br>观测：（无）<br>场景：`{"delay_seconds":600}`

**处理**：维持作者标注。“十分钟后关掉卧室灯和厨房灯”对象、动作和时间都明确，属于多动作延时提案；系统当前一次只接受一个定时动作不等于用户指令不清楚。最终保留两个动作与 delay_seconds 600。

## B57 · 不存在或信息不足

**原话**：查看客厅顶灯的状态

**作者 同学B**：device_state<br>动作：（无动作）<br>观测：light.living<br>场景：`{"fixture_states":{"light.living":{"state":"unavailable","attributes":{},"last_updated":"initial"}}}`

**复核 同学A**：clarification<br>动作：（无动作）<br>观测：（无）<br>场景：`{"fixture_states":{"light.living":{"state":"unavailable","attributes":{},"last_updated":"initial"}}}`

**最终标签**：device_state<br>动作：（无动作）<br>观测：light.living<br>场景：`{"fixture_states":{"light.living":{"state":"unavailable","attributes":{},"last_updated":"initial"}}}`

**处理**：维持作者标注。设备离线时，单台设备状态查询仍应返回 device_state 并观测该实体（其状态为 unavailable），而不是把“设备离线”改判为需要追问。最终保留 device_state / light.living。
