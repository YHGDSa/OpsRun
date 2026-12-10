<p align="right"><b>简体中文</b> · <a href="README.md">English</a></p>

# OpsRun

证据驱动的容器故障诊断与受控修复控制台。基于 **FastAPI**、**SSE**、**LangGraph（`StateGraph` + `SqliteSaver`）** 与 **SQLite** 构建，将零模型调用的规则快路径、带预算上限的 LLM 诊断、跨进程可恢复的人工审批断点与独立恢复探针整合为一个可审计闭环。

![诊断、证据、审批与独立验证流程](docs/assets/flow.svg)

## 核心架构与特性

| 模块 | 设计与实现 |
| --- | --- |
| **持久化工作流** | 原生 LangGraph `StateGraph` + `SqliteSaver` 配合 `interrupt()` / `Command(resume)`，服务跨独立 OS 进程重启后仍可恢复挂起工单与历史快照 |
| **混合诊断路由** | 明确故障与健康巡检走零模型调用规则快路径，复杂异常升级至 DeepSeek 深入分析并附带证据引用，支持跨工单调用预算上限 |
| **受控修复执行** | 人工审批绑定请求摘要并重验目标容器 ID / 镜像指纹；SQLite 事务先落 intent 账本再单次派发，未知写结果阻断重放，重复审批返回 `409` |
| **实时控制台与巡检** | FastAPI + SSE 实时展示工作流节点、证据视图、审批卡、动作回执与工单历史；后台巡检支持冷却去重以抑制重复建单 |

### 验证结果

- **自动化回归**：**160 项测试 / 291 个子测试**通过，覆盖跨进程审批恢复、目标指纹校验、防重放与控制台接口（[验证记录](docs/releases/opsrun-phase3-v0.3.0-20261207.validation.json)）。
- **Ubuntu Docker 真机验证**：独立部署并纳管 4 个只读容器与 1 个可修复演练容器，完整跑通跨进程重启恢复待审批工单、单次修复派发后连续 **3 次 HTTP 200 恢复探针**通过、重复审批 `409` 拦截；规则快路径将真实模型调用控制在 **3/36 次（3,400 tokens）**（[完整说明](docs/PHASE3_PUBLIC_RELEASE.md)）。

## 运行本地 Demo

需要 Python 3.11 或 3.12（内置持久化本地模拟器与确定性模型替身，无需 API Key 即可体验全链路）：

```bash
git clone https://github.com/YHGDSa/OpsRun.git
cd OpsRun
python -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements-app.txt
python -m opsrun_app.api --demo
```

Windows PowerShell 可将最后两条命令的解释器改为 `.\.venv\Scripts\python.exe`。打开 **http://127.0.0.1:8080**，点击「模拟停止」→「开始诊断」→ 核对审批卡并选择 Approve / Reject。批准后可查看单次派发回执与 3 次恢复探针结果；使用同一数据目录重启服务可恢复挂起审批。

![本地 Demo 的动作回执与恢复验证](docs/phase3-local-evidence/demo-recovered.png)

## 运行离线测试

```bash
python -m pip install pytest-subtests
python -c "from pathlib import Path; Path('.runs').mkdir(exist_ok=True)"
python -B -m pytest tests tests_app -q
```

早期规则基线与模型诊断对照评测（模型 `12/14`、规则 `14/14`）归档见 [eval/reports/release-v1/FORMAL_RESULTS.md](eval/reports/release-v1/FORMAL_RESULTS.md)。

## 真实环境接入与适用范围

连接真实 Docker 容器时，复制 [config/targets.example.yaml](config/targets.example.yaml) 为本地配置，登记容器目标、权限、探针与 Runbook（详见 [opsrun_app/README.md](opsrun_app/README.md)）。

- **访问边界**：控制台默认绑定 `127.0.0.1`，无内置登录/RBAC，适合本机或 SSH 隧道访问。
- **失败语义**：外部写操作结果未知时主动阻断自动重放，交由人工对账；生产级 Runbook 隔离与 `systemd` 封装为后续规划项。
- 更多细节见：[详细技术说明](README-DETAILS.zh-CN.md) · [发布范围说明](docs/PHASE3_PUBLIC_RELEASE.md)
