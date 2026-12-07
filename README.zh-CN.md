<p align="right"><b>简体中文</b> · <a href="README.md">English</a></p>

# OpsRun

面向已登记容器的故障诊断与人工审批修复控制台。第三阶段提供 FastAPI Web 界面、SSE 事件、原生 LangGraph 审批断点，以及 SQLite 工作流与派发记录。

![诊断、证据、审批与独立验证流程](docs/assets/flow.svg)

## 运行本地 Demo

需要 Python 3.11 或 3.12。

```bash
git clone https://github.com/YHGDSa/OpsRun.git
cd OpsRun
python -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements-app.txt
python -m opsrun_app.api --demo
```

Windows 可将最后两条命令的解释器改为 `.\.venv\Scripts\python.exe`。打开 **http://127.0.0.1:8080**，点击「模拟停止」→「开始诊断」→核对审批卡→Approve 或 Reject。

批准后查看单次动作回执和三次恢复采样。同一数据目录下重启服务，仍可从历史工单恢复待审批状态。Demo 使用持久化本地模拟器与确定性模型替身。

![本地 Demo 的动作回执与恢复验证](docs/phase3-local-evidence/demo-recovered.png)

## 第三阶段 · v0.3.0

| 模块 | 已实现行为 |
| --- | --- |
| 工作流 | 原生 StateGraph、SqliteSaver、interrupt、Command(resume) |
| 诊断 | 规则优先、可选 DeepSeek 深入分析、证据引用 |
| 受控修复 | 登记容器 start/restart、精确绑定人工审批、SQLite intent 后单次派发 |
| 控制台 | FastAPI、SSE、证据视图、审批卡、回执和历史 |
| 巡检与预算 | 持久化开关、冷却去重、跨工单模型调用硬上限 |

所附发布验证记录为 **160 项测试通过、291 个子测试通过**，有两项依赖弃用警告，使用已有 Python 3.11 环境。[原始发布验证记录](docs/releases/opsrun-phase3-v0.3.0-20261207.validation.json)

12 月 5 日 M3 报告记录 AC-1～AC-10 验收通过，包括审批跨进程恢复、一次真实容器启动、三次 HTTP 200 核验，以及两个只读模型任务，合计 **3 次请求、3,400 tokens**。这些属于历史验收结果。[公开版第三阶段说明](docs/PHASE3_PUBLIC_RELEASE.md)

## 离线测试

```bash
python -m pip install pytest-subtests
python -c "from pathlib import Path; Path('.runs').mkdir(exist_ok=True)"
python -B -m pytest tests tests_app -q
```

仓库保留四个明确列入交接包的 v1 离线回放输入。v1 冻结评测结果仍单独展示为模型 **12/14**、规则 **14/14**。[v1 正式结果](eval/reports/release-v1/FORMAL_RESULTS.md)

## 真实环境与适用范围

将 [配置示例](config/targets.example.yaml) 复制为独立本地配置，登记容器、权限、探针与 Runbook。真实模型需自行配置凭据和预算，完整入口见 [应用使用说明](opsrun_app/README.md)。

控制台默认绑定 loopback，适合本机或用户自己的 SSH 转发，无登录/RBAC。外部写结果未知时需要人工对账。生产 Runbook 隔离、Web 用量顶栏与 systemd 用户服务仍为后续事项。

[v1 详细交接](README-DETAILS.zh-CN.md) · [公开发布范围](docs/PHASE3_PUBLIC_RELEASE.md)
