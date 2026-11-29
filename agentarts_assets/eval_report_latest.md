# SenseHome 50 条冻结用例本地功能验证

## 验证范围

本报告仅记录本地 `DemoApp` 软件模拟器的冻结用例结果。测试没有启动 AgentArts 工作流、没有调用 MaaS，也没有连接真实设备。用例覆盖提案校验及少量模拟确认场景。

本次没有运行真实静态场景或大模型基线，因此不提供三方案对照通过率或错误动作派发率。

| 本地功能指标 | 结果 |
| :--- | :---: |
| 冻结用例通过 | 50 / 50 |
| 预期结果不匹配 | 0 |
| 包含显式确认的场景 | 3 |
| 本地处理耗时 P50 / P95 / Max | 10.72 / 59.06 / 113.23 ms |

以上耗时不含云端模型、网络或真实平台调用，受运行机器与当前进程状态影响。

## 分场景结果

| 评测维度 | 通过 / 总数 | 通过率 |
| :--- | :---: | :---: |
| `leave_home_dynamic` | 8 / 8 | 100.0% |
| `leave_home_kb` | 2 / 2 | 100.0% |
| `scene_control` | 10 / 10 | 100.0% |
| `read_only_inspection` | 5 / 5 | 100.0% |
| `clarification_ambiguous` | 7 / 7 | 100.0% |
| `safety_negation_guardrail` | 8 / 8 | 100.0% |
| `privacy_local_bypass` | 4 / 4 | 100.0% |
| `state_drift_and_idempotency` | 3 / 3 | 100.0% |
| `care_sos_advisory` | 3 / 3 | 100.0% |
