# 全屋口语验收

## 已归档的第一轮

2026 年 12 月 11 日，双人交叉复核的 120 条口语完成了首次评测。规则答对 76 条，DeepSeek 路径答对 73 条，其中明确请求 52/99、应澄清请求 21/21，模型控制提案的模拟确认和读回为 34/34。[冻结归档与校验清单](household-blind-120-baseline/baseline_manifest.json) · [首轮评测](deepseek_blind_eval_20261211.json)

12 月 12 日，更新后的规则路径通过了派生错误集 47/47，并在已经公开答案的原语料上通过明确请求 99/99、应澄清请求 21/21。可立即确认的提案有 74 条，均在软件模拟器读回并通过重复请求核验。误控提案、只读派发和错误模拟派发均为 0。多设备分批和定时另有执行测试。下一轮独立验收使用新口语，DeepSeek 也在新语料上重新测量。[47 条开发错误集](../../src/SenseHome-6G/v11/examples/household_development_errors_20261211.jsonl) · [错误集回归](household_development_errors_local_20261212.json) · [已见语料回归](household_known_corpus_regression_20261212.json)

## 准备未参与开发的指令

复制口语标注表，删除四行样例，填入同学编写和复核的指令。每行是一条指令或一段对话，用两个不同代号记录编写和复核。请两位同学在看到模型结果前完成复核。保存为 UTF-8 CSV，保留评测报告里的 `corpus_sha256` 对照所用版本。仓库里的既有 120 条用于工程开发和比较。[口语标注表](../../src/SenseHome-6G/v11/examples/household_annotations.example.csv)

| 列名 | 填法 |
| --- | --- |
| `id`、`category`、`text` | 唯一编号、类别和完整原话。覆盖跨房间、相对数值、查询、排除、反问与歧义、定时与条件。 |
| `status` | 即时控制或定时提案为 `awaiting_confirmation`，分批为 `batch_review`，查状态为 `read_only_report` 或 `device_state`，需要追问为 `clarification`。 |
| `actions` | 每项另起一行，用 `实体ID\|服务\|数值`，开关可省略数值。调光四成为 `light.reading\|light.turn_on\|40`。按预期执行顺序填写。 |
| `observations` | 查状态时填写实体 ID，多个 ID 用空格隔开。 |
| `author`、`reviewer` | 分别填写两人的代号。报告省略个人代号。 |
| `scenario_json` | 可选。延时、事件条件、此前对话和起始状态由技术同学补齐。需要先提出澄清或控制提案的对话可填写 `prior_turns`。上轮目标影响续问时，同时填写该轮的 `actions`。[现有用例的字段](../../src/SenseHome-6G/v11/examples/household_holdout_v1.jsonl) |

第一轮可收集 120 条。给定同一套测试设备目录和初始状态，先确定整句预期，模型评测和规则评测复用同一份表。默认模拟器的设备 ID 可从测试网页查询。要测真实全屋目录时，先对照现场设备清单配置用例中的目录和初始状态，再在 HA 上复验代表性用例。

下一轮请两位同学各写 60 条并交叉复核。两人使用同一份设备清单，每人覆盖 10 类各 6 条，保留可明确执行和确实需要澄清的请求。复核时先只看原话和场景，自行标注后再对比作者答案，记录分歧和裁决。相对调节填真实起始状态，续答填前轮对话，延时和条件填触发字段。请交冻结 CSV、两份复核记录、分歧记录和 SHA-256。冻结前只运行格式校验。 [上一轮交叉复核流程](household-blind-120-baseline/README.md) · [空表格式](../../src/SenseHome-6G/v11/examples/household_annotations.example.csv)

## 跑评测

在 Windows PowerShell 中切到仓库的 `src/SenseHome-6G/v11` 目录。以下命令从本机当前账户的加密文件加载 DeepSeek Key，并在评测后从当前 PowerShell 环境移除它。用实际 CSV 路径替换第一行。

```powershell
$annotations = 'C:\captures\household-review.csv'
$report = Join-Path $env:LOCALAPPDATA 'SenseHome\household-reviewed.json'
$savedKey = Get-Content -LiteralPath (Join-Path $env:LOCALAPPDATA 'SenseHome-DeepSeek.dpapi') | ConvertTo-SecureString
try {
    $env:DEEPSEEK_API_KEY = [System.Net.NetworkCredential]::new('', $savedKey).Password
    python -X utf8 -B evaluate_household.py --annotations $annotations --with-deepseek --confirm-simulated --output $report
} finally {
    Remove-Item Env:DEEPSEEK_API_KEY -ErrorAction SilentlyContinue
}
```

本机模型运行时可用 `--with-local-model --local-model-port 18180`，端口和模型访问密钥取该本机模型服务的配置。省略模型选项时只跑本地规则。

## 核对报告

- `by_expected_outcome` 分别给出明确请求和应澄清请求的正确率及分母。首轮目标可采用两组均达到 90%。模型服务错误计为该句未通过。
- `paired_comparisons` 记录同一份语料上模型路径新增答对和退化的案例 ID。`model_control` 记录有模型调用记录的控制提案中，多少与标注完全一致，多少通过模拟确认、状态读回和重复请求核验。
- `wrong_control_proposals`、`read_only_service_calls` 和 `wrong_simulated_dispatches` 都应为零。只读、控制数值和排除项按预期动作与查询实体逐条核对。
- 在实际 HA 上复验通过的软件用例时，分别保留确认前状态、实际设备变化、平台读回和重复请求回执。
