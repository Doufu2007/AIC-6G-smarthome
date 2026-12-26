# AgentArts 联合试验导出核验

从仓库根目录运行。程序仅处理本地文件，不调用云服务，不上传记录。历史格式复核使用已存会话摘要和原始导出。

```powershell
python -B -X utf8 scripts/audit_joint_exports.py --historical --traces ../联调取证1215/traces.csv --spans ../联调取证1215/final/spans.csv --events ../联调取证1215/events.jsonl
python -B -X utf8 -m unittest discover -s scripts -p test_joint_exports.py
```

[历史格式复核](joint_export_archive.json)核对了旧联合任务 1 条根 Trace 的 3,961 token 和两次单独调用 2 条根 Trace 合计 2,347 token。旧调用不构成配对串并行实验。没有新线上性能、成功率或计费结论。

## 复核下一次计费试验

依照[现场手册](field-guide-1226.md)在隔离模拟器获得 joint_trial.py 的 --live-isolated 输出。使用单独窗口导出覆盖整个试验的 traces.csv、spans.csv，另从受控只读网关导出相同期间的 events.jsonl。保留原始列名和 UTF-8 编码。导出时勿只保留成功记录。以安全的现场目录替换下面的路径，原始文件不进仓库。

```powershell
python -B -X utf8 scripts/audit_joint_exports.py --trial ../joint-live.json --traces ../traces.csv --spans ../spans.csv --events ../events.jsonl --out ../joint-audit.json
```

- 每轮预计联合 1、串行 2、并行 2 条根 Trace。以原始会话编号的 SHA-256 匹配客户端摘要，要求会话和根编号唯一、HTTP 成功、Trace 状态成功、Token 数可解析。
- 旧 M2 根 Trace 的输出不含 read_id。Span 导出需包含会话、成功状态和读取编号，联合分支还应分别出现读取、SOP-002 与两者合并的输出。不提供 --spans 时仍给出根 Trace 匹配覆盖，完整验收失败。
- 检查每个计划读取编号对应唯一只读工具事件、门磁 off、温度 24 和零写入。遇到写入、缺少写入计数、额外工具调用、客户端失败、缺失或重复编号时阻止完整通过。历史模式允许较宽导出期间的无关只读调用。
- 输出仅含组名、轮次、错误类别、覆盖与用量。matched_traces 统计已匹配的成功根记录，verified_tokens 仅汇总完整核验轮次。某组未全过时 all_rounds_tokens 为空。失败请求可能仍被计费，需另对账单。
- 返回码 0 表示此次导出核验通过，1 为证据缺失或冲突，2 为格式或文件错误。程序不能证明导出未被截断、实际设备状态、云账单或时间因果关系。
