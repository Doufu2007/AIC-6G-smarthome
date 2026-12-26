# 家庭口语组合规则和迁移回放

2026 年 12 月 26 日，在软件模拟器内，使用原始请求经 Web 控制台同一路径生成提案。运行时未连接外部模型、华为云或住户设备。结果适用于本地规则，不能据此推出多智能体的收益。

## 结果和范围

| 语料 | 原路径 | 修订路径 | 明确请求误澄清 | 修订后确认、读回和重放 |
| --- | ---: | ---: | ---: | ---: |
| 新建组合开发集，60 条 | 24/60 | 60/60 | 35/40 → 0/40 | 28/28 |
| 仓库历史口语集 household_holdout_v1，120 条 | 81/120 | 92/120 | 38/83 → 27/83 | 35/35 |
| 原脚本归档语料，已见 | 已有修订回归 120/120 | 120/120 | 修订后 0/99 | 74/74 |
| 原有开发集，30 条 | 本轮只核对修订版 | 30/30 | 见评测输出 | 14/14 |

前两组的[配对统计、摘要及具体失败编号](household-compositional-v2.json)来自同一评测器和同一设备目录，只换回原提交的三个语义模块。两组均未出现从对到错的用例，未出现错误控制提案、确认前写入或错误模拟派发。仅对动作、对象和预期完全一致的即时提案进行确认。该步骤会检查独立读回和相同请求重放，不能据此计算任意输入的真实误操作率。

1. [60 条组合开发集](../../src/SenseHome-6G/v11/examples/household_compositional_v2.jsonl)由开发代理编写，在改代码前冻结。相对量 4/16 → 16/16，只读 0/12 → 12/12，排除控制 1/12 → 12/12，反例 19/20 → 20/20。首轮明确请求只答对 5/40。开发后 40/40 和 20/20 分别衡量明确请求及应澄清请求，不能当作盲测。文件 SHA-256 为 57594fdfae0520a25e464d7a58c426cb861290b65019bed539525f3fed0314ef。
2. [旧仓库 120 条](../../src/SenseHome-6G/v11/examples/household_holdout_v1.jsonl)与双人复核 CSV 是两份不同数据。第一轮针对 60 条的修改没有带来整集迁移收益，仍为 81/120。之后根据失败类型改进多房间作用域、量词、传感器查询和开关动词，才得到表中的开发回归分数。此时 83 条明确请求仅 55 条正确，口语改写仅 4/20。仍难处理带背景叙述、省略主语或多重条件的句子。对未能完整绑定的请求应继续追问，不能截断条件后派发动作。
3. [24 条追加审计](../../src/SenseHome-6G/v11/examples/household_audit_24.jsonl)由另一代理编写。前两轮修改后的首次结果均为 15/24。随后开放审计样本用于改进语气词、无标点的排除边界和门磁指代。已见回归为 24/24，10/10 确认读回。三组数据均已用于开发。下一轮独立评估需按 [E05 独立采样说明](household-blind-e05/README.md) 冻结新语料。

## 实现与保护

- 相对温度支持半度、整数、十进制及中文小数，亮度区分百分点与其他单位。数值从平台当前状态计算，随后沿用设备能力、量程、步长和确认前状态检查。亮度“一点”沿用项目既有的 10 个百分点约定。
- 排除列表逐项绑定到目录，拒绝不存在的房间。明确保留的实体在执行前再次核对。全屋关灯的提案不得越界、改为开灯或夹带调光数据。若控制范围完全落在保留范围内则追问。
- 只读问句区分环境温度与空调设温，对复合传感器逐个核对。问门口灯不再额外查询入户门磁。同名门磁及别名冲突会触发澄清。
- [专项测试](../../src/SenseHome-6G/v11/tests/test_household_composition.py)覆盖自定义房间、同名设备、缺失区域、云端候选越界、状态读回及 79 条否定、延时、冲突、条件和尾部语义反例。反例检查未出现即时动作提案、分批计划或设备写入。

## 复现

在仓库根目录的 PowerShell 执行下列命令。配对程序在临时目录隔离运行，只替换 catalog_planner.py、household_intents.py 和 checklist.py，原版由 Git 读取 e8d3c01。没有 Git 历史时可以传入 --baseline-dir 指向可信的原版 v11 目录。单独运行修订版不需要 Git。

~~~powershell
Set-Location src/SenseHome-6G/v11
python -B -X utf8 -m unittest discover -s tests -p 'test_household_composition.py'
python -B -X utf8 evaluate_composition.py --output "$env:TEMP/household-paired.json"
foreach ($dataset in 'household_compositional_v2','household_holdout_v1','household_development_cases','household_audit_24') {
    python -B -X utf8 evaluate_household.py --cases "examples/$dataset.jsonl" --confirm-simulated --output "$env:TEMP/$dataset.json"
}
python -B -X utf8 evaluate_household.py --annotations ../../../docs/verification/household-blind-120-baseline/final/household_annotations_blind_120.csv --confirm-simulated --output "$env:TEMP/household-known.csv.json"
~~~

配对程序仅保留确定性计数和编号，排除逐次随机请求标识、提案标识及耗时。若需要查看具体动作和延迟，可查独立执行产生的 JSON。评测器将对象和动作顺序纳入评分。其澄清分类未检查追问文本是否足够具体。
