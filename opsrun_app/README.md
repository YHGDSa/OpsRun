# OpsRun 第三阶段：M1～M3 交付与使用

2026-12-05。此包独立于冻结的 v1，未导入或修改 `opsrun/`、`eval/`、`tests/`、`requirements.lock`、`.runs/` 或旧交付物。M3 已由验收官完成本地前置修补、Ubuntu 独立部署与 AC-10 真机闭环，详见 [M3 部署验收报告](../docs/PHASE3_PUBLIC_RELEASE.md) 与 [结构化验证记录](../docs/releases/opsrun-phase3-v0.3.0-20261207.validation.json)。本次接续仅核对本地代码、复跑测试并同步说明，未访问远端或追加真实模型请求。

按 M3 验收记录，部署目录为 `/home/<user>/opsrun-app`，监听 `127.0.0.1:18088`；真实 `deepseek-flash` 已用 3/36 次（全部 returned，合计 3,400 tokens）。这些是验收时的快照，不表示本轮重新探测了远端运行状态。Windows 访问方式：

```powershell
ssh.exe -N -L 18088:127.0.0.1:18088 your-host
```

随后打开 <http://127.0.0.1:18088>。

## 安装与 Demo

在仓库根目录运行（已有 `.venv` 时）：

```powershell
.venv/Scripts/python.exe -m pip install -r requirements-app.txt
.venv/Scripts/python.exe -B -m opsrun_app.api --demo
```

打开 <http://127.0.0.1:8080>。点击「模拟停止」→「开始诊断」→核对审批卡→Approve，查看单次动作回执与连续三次恢复采样。Reject 不执行写操作。勾选深入分析可体验标有 Demo 的确定性模型替身及真实本地 Runbook 检索，无付费请求。

默认数据在 `data/opsrun-app/`，可用 `--data-dir` 指定独立目录、`--port` 改端口。退出后以相同数据目录重启，点击历史工单即可恢复待审批内容；不要删除数据库来模拟重启。Demo 容器状态也持久化。

## 实现清单

- `config.py`：强类型 YAML 白名单、权限/动作/探针校验、相对路径按配置文件目录解析；示例见 `config/targets.example.yaml`。
- `docker_adapter.py` / `tools.py`：真实 Docker CLI 参数数组与固定超时；inspect 字段投影不返回 Env、Labels、Health 日志；16 KiB 日志裁剪与脱敏；已登记 HTTP/TCP 探针（不跟随重定向、不读代理环境）；宿主磁盘/内存/load；真实 Markdown/TXT 的关键词检索、行号和原文摘要。
- `graph.py`：可序列化 `OpsState`、真实 `StateGraph` + `SqliteSaver`、规则优先/LLM 兜底、原生 `interrupt()` 与 `graph.invoke(Command(resume=...))`。LangGraph 0.2 的顶层 None 通道在重建时会丢失，因此空状态使用 `{}` / `""`，不使用闭包业务状态。
- `llm.py`：未配置 key 时明确停止；真实客户端仅支持 POSIX、owner-owned 0600 非符号链接文件，配置路径保留符号链接以便 O_NOFOLLOW 拒绝；默认模型 deepseek-flash、关闭 thinking；单工单最多 8 次请求，跨工单预算由 SQLite 派发前 intent 占额；输入最多 16 KiB（图层采用保守 14 KiB 预算）、输出最多 512 tokens、响应字节上限、总超时 15 秒、无自动重试。模型与规则输出均绑定当前 evidence_id；引用校验是结构校验，不宣称自动证明语义正确。
- `ledger.py`：独立 SQLite FULL 同步、BEGIN IMMEDIATE、审批摘要/有效期/权限/完整 ID/镜像及执行前状态校验；先提交 intent 再单次派发；intent/unknown 阻断目标与同容器别名；重复 action_id 不重放。未知结果需人工检查真实容器并对账，没有自动解除接口。
- `store.py`：显式 SQLite 事务、工单索引、单调事件 ID 的 SSE 日志、巡检冷却与开关、持久化模型调用占额及 usage；流程状态及历史仍直接读取 Checkpointer。`GET /api/llm/usage` 提供模型、整批上限和调用记录；服务端异常使用 `workflow_error` SSE 事件。
- `api.py` / `web/index.html`：127.0.0.1 默认绑定、同源写请求保护、总览/自然语言诊断/证据锚点/审批倒计时/Approve/Reject/回执/历史；SSE 在挂起期间保持连接，恢复时实时展示节点，支持 Last-Event-ID / after 断点回放。
- `watcher.py`：后台定时巡检、立即巡检、持久化开关及原子冷却去重；巡检只建诊断工单，写动作始终需要人工批准。

SQLite 图调用锁跨进程串行化工作流，适用于本 MVP 的单机低吞吐场景。进程崩溃会释放锁。非审批节点意外中断的工单显示 interrupted，不自动恢复写节点；此版本专门支持已持久化审批断点的恢复。

## 测试与验收入口

Windows 沙箱的默认临时目录曾使旧测试的原子替换报 WinError 650；将 TEMP/TMP 放到新增测试目录即可。沙箱还会阻塞 asyncio 的本机 socketpair，API 测试和浏览器实测应在普通本地终端运行。

```powershell
New-Item -ItemType Directory -Force .app-test-tmp | Out-Null
$env:TEMP=(Resolve-Path .app-test-tmp).Path
$env:TMP=$env:TEMP
.venv/Scripts/python.exe -B -m unittest discover -s tests -q
.venv/Scripts/python.exe -B -m pytest tests_app -q --basetemp=.app-test-tmp/pytest
.venv/Scripts/python.exe -m pip check
```

`tests_app/` 覆盖：真实 Saver 关闭/重建、两个独立 Python 子进程间审批恢复、批准/拒绝/过期/指纹漂移/并发点击、readonly 与权限撤销、未知写及崩溃 intent、陈旧工单、独立验证失败、路由/日志异常/模型预算/循环/非法证据、工具安全、模拟凭据零泄露、API/SSE/巡检与 Demo 重启闭环。

M1/M2 首次交付合并执行 `python -B -m pytest tests tests_app -q`：**159 passed（原有 103 + 新增 56），291 subtests passed，33.26 秒**，原始记录保留。

M3 代码同步后本地独立复跑：**160 passed（v1 103 + 应用 57），291 subtests passed，36.80 秒**。两项依赖弃用警告不影响通过；`pip check` 无冲突，受保护目录 Git diff 为空；`artifacts/opsrun-release-v1.delivery.json` 中全部 445 项文件的 SHA-256 与当前文件一致。

浏览器已实际完成：总览→模拟停止→诊断→审批挂起→停止并重启服务进程→历史工单→Approve→dispatch_count=1→间隔 1 秒的三次恢复采样全通过，页面错误栏为空。截图与自动化复跑结果位于 `docs/phase3-local-evidence/`。

浏览器还实际完成强制深入分析→日志与 Runbook 原文证据→Reject，结果为 rejected、无动作回执，页面错误栏为空。验证用本地服务在检查完成后停止；验收者可按上面的启动命令自行开启 Demo。

上述浏览器记录属于 M1/M2 本地 Demo。后续验收官已报告 AC-1～AC-10 全部通过：真实演练容器审批跨进程恢复、单次启动与三次 HTTP 200 验证，以及两个真实模型只读诊断任务。详见开头链接的 M3 报告与验证 JSON；本次本地复跑不替代该真机验收，也不外推持续稳定性或通用诊断正确率。

## 真实配置与后续优化

将 `config/targets.example.yaml` 复制成独立 `targets.yaml`，按实际主机填写，默认无模型客户端；不带 `--demo` 时加载真实 DockerAdapter：

```text
python -m opsrun_app.api --config config/targets.yaml --data-dir data/opsrun-app
```

现有 Ubuntu 纳管清单与预算以 M3 报告为准；扩展容器名单或模型预算时需按新的授权执行。配置 `key_file` 才会启用真实 DeepSeek 客户端。所有端点仅面向本机或用户自己的 SSH 转发，不包含登录/RBAC。

后续轻量优化候选：生产 Runbook 与 v1 合成 `diagnosis.md` 隔离；Web 顶栏显示 `/api/llm/usage` 额度；将现有 `start.sh` 升级为 `systemd --user`。本次状态同步未实施这些优化，也未修改远端部署。

LangGraph 行为核对参考：[原生 interrupts](https://docs.langchain.com/oss/python/langgraph/interrupts)、[Checkpointer](https://reference.langchain.com/python/langgraph/checkpoints)。实际运行锁定现有 v1 的 LangGraph 0.2.76 / checkpoint 2.1.2，新增 SQLite Saver 2.0.11，未升级旧依赖。
