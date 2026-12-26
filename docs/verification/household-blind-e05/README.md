# E05 全屋口语独立盲测

旧目录的 build_corpus.py 可以生成作者、复核与裁决文件，单凭这些文件不能证明真人独立标注。旧成绩只作为历史回归。新一轮需分别保存真人原始稿、独立复核与分歧裁决，且先冻结再运行。

2026 年 12 月 11 日的首轮结果中，规则对 44/99 条明确请求返回澄清，DeepSeek 路径对 45/99 条返回澄清。两条路径都答对了 21/21 条应澄清请求。新一轮用独立编写的口语测量两个方向。首轮语料及其后续调优结果作为已见回归基线归档。[首轮评测原始行](../deepseek_blind_eval_20261211.json) · [旧语料归档清单](../household-blind-120-baseline/baseline_manifest.json)

## 同学 A 和 B

1. 各自独立编写 60 条新口语。沿用每人 10 类各 6 条的安排，使用同一套设备目录与能力表。指令要像真实住户说的话。可优先设计只差一个关键信息的明确请求和应澄清请求，涵盖设备别称、多房间、数值、保留项和续答。[设备目录与十类说明](../household-blind-120-baseline/README.md#测试设备目录) · [标注空表](annotations.template.csv)
2. 给对方的盲表只提供 ID、类别、原话和可供系统看到的上下文。`context` 可写初始设备状态、前轮原话、目录和已知事实。预期状态、目标实体、动作、时间和前轮的标准答案由编写者独立保存。打散原话顺序，避免把相邻的对照句作为提示。[盲表模板](blind.template.csv)
3. A 复核 B 的 60 条，B 复核 A 的 60 条。各自根据盲表填写完整标注，在两份复核表保存后对照作者答案。对分歧保留 ID、作者标签、复核标签、裁决标签和理由。先确定语义真值，再冻结最终表。[标注空表](annotations.template.csv)

### 判断是否需要追问

- 结合当前设备目录、状态和前文，若操作、目标与必要参数都能唯一确定，标记相应执行提案或只读结果。口语别称有唯一对应、相对量有起始状态、续答有唯一指代，都属于明确请求。
- 若缺少关键参数或存在多个合理目标，标记 `clarification`，并在复核记录写清应追问哪项。目录内无可用目标或请求不受支持时，沿用项目现有结果类型，并在复核记录保留具体原因。`clarification` 的动作和观测列留空。
- 即时和受支持的定时、条件提案用 `awaiting_confirmation`，分批用 `batch_review`，只读查询用 `read_only_report` 或 `device_state`。多动作在 `actions` 单元格中按顺序换行，查询实体在 `observations` 中以空格分隔。[字段与适用范围](../household-language-acceptance.md#准备未参与开发的指令)
- `scenario_json` 可填初始状态 `fixture_states` 或 `fixture_actions`、续答 `prior_turns`、相对定时 `delay_seconds`、事件条件 `trigger` 和分批 `batch_sizes`。每条续答是一条独立用例，并以最后一轮作为澄清指标的观察点。默认聚焦相对定时与状态触发。[场景字段实例](../../../src/SenseHome-6G/v11/examples/household_holdout_v1.jsonl)

## 交接、冻结与执行

1. 收齐作者草稿、盲表、独立复核表、分歧记录和最终 UTF-8 CSV。模型见到新语料前，核对每位作者和类别的数量，保存最终 CSV 的 SHA-256、设备目录版本和待测提交。编写和复核期间只运行格式校验。
2. 在仓库根目录的 PowerShell 执行以下命令。校验会显示条数、类别、预期状态和 CSV 摘要，并检查本表与既有语料的规范化原话重复。人工复核仍需判断语义上明显复用的句子。

   ```powershell
   $annotations = 'C:\captures\E05\household_annotations_e05.csv'
   python -X utf8 -B docs/verification/household-blind-e05/validate_frozen.py $annotations
   ```

3. 使用同一份冻结 CSV 和模拟器配置。以下命令运行规则路径。需要与当前 DeepSeek 路径配对时，按验收页配置模型，并在同一命令加 `--with-deepseek`，一次生成规则、模型和逐条配对报告。固定模型、提示词、评测代码和运行配置。核对输出的 `corpus_sha256` 与冻结值一致。[DeepSeek 运行命令](../household-language-acceptance.md#跑评测)

   ```powershell
   $report = 'C:\captures\E05\household-e05.json'
   python -X utf8 -B src/SenseHome-6G/v11/evaluate_household.py --annotations $annotations --confirm-simulated --output $report
   ```

## 报告

| 关注项 | 取值 |
| --- | --- |
| 明确请求误澄清率 | `clarification.false_clarification_rate_pct` 为明确请求收到有效澄清的条数除以明确请求总数。`false_clarification_ids` 可定位原始行。 |
| 澄清精确率 | `clarification.precision_pct` 为整句判定正确的应澄清用例数除以有效澄清返回数。 |
| 应澄清召回率 | `clarification.recall_pct` 为整句判定正确的应澄清用例数除以应澄清用例总数。 |
| 明确请求整句正确率与配对差异 | 见 `by_expected_outcome.clear` 和 `paired_comparisons`。可沿用明确请求整句正确率与应澄清召回率均达到 90% 的初始工程目标。 |
| 执行与运行 | 报告误控提案、确认前写操作、只读写操作、错误模拟派发、确认与读回、云端错误、P50 和 P95。 |

明确请求的分母包括可提案和只读请求。`model_unavailable` 和 `invalid_candidate` 计为整句失败并保留错误原因，澄清返回数仅计有效澄清。评测器核对结果类型、预期动作、上下文和派发。追问是否命中缺失项由人工复核。分母为零时记录 `null`。每个比例同时报告原始分子和分母，可附按用例计算的 95% Wilson 区间。若采用成对口语变体，附变体组与作者分组结果以呈现相关性。复用错误条目调优后，下一次独立验证另收新语料。[评测器](../../../src/SenseHome-6G/v11/evaluate_household.py)

## 新一轮工作表

在仓库根目录使用 Python 3.10 或以上版本。只能向相应标注者分别交接本人文件。目录放在仓库外，保留原始文件交接时间及分歧记录。脚本只验证结构、重复项与交叉复核表的一致性。

1. 首次使用 `python -B -X utf8 scripts/blind_round.py prepare ../private-E05` 创建空白工作表。已收到空白工作簿时直接使用实际目录。
2. 收到独立填写的 author_A.csv 和 author_B.csv 后运行 `python -B -X utf8 scripts/blind_round.py blind ../private-E05`。生成打乱顺序并隐藏预期结果的 review_A.csv 和 review_B.csv。前轮仅给原话，真实主持人另核对上下文是否泄露答案。
3. 两人各自填好复核表的答案，主持人运行 `python -B -X utf8 scripts/blind_round.py compare ../private-E05`。对 decisions.csv 中列出的每个分歧，在 choose_author_or_review 选择 author 或 review，在 reason 中写理由。若两者均错，保留原稿后另建修订批次，不强选。
4. 运行 `python -B -X utf8 scripts/blind_round.py freeze ../private-E05` 生成 final.csv 和 freeze.json。交独立保管人固定摘要和待测提交号。以下命令只做本机模拟器评测。复核摘要无变化后再运行，保留首次结果。

```powershell
python -B -X utf8 docs/verification/household-blind-e05/validate_frozen.py ../private-E05/final.csv
python -B -X utf8 src/SenseHome-6G/v11/evaluate_household.py --annotations ../private-E05/final.csv --confirm-simulated --output ../private-E05/first-result.json
```
