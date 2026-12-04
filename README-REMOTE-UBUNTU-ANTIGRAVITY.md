# Windows → Ubuntu NAS → Antigravity Agent

更新：2026-12-02（Asia/Hong_Kong）。供 OpsRun 总管立即读取。SSH 主机、CLI 路径与帮助命令已于本轮只读验证；历史模型与协议结果另行标注。

## 已确认入口

| 项目 | 值 |
|---|---|
| Windows SSH 别名 | agentmemory-hub |
| 首选地址 | 100.114.0.81（Tailscale） |
| 历史局域网备用 | 192.168.1.2，只有当前网络可达时使用 |
| Ubuntu 用户 | siencloud |
| 预期 hostname | siencloud-Jasper-Lake-Client-Platform |
| Windows 密钥引用 | `$env:USERPROFILE\.ssh\id_ed25519_agentmemory_nas` |
| 远端 CLI | /home/siencloud/.local/bin/agy |
| CLI 工作目录 | /home/siencloud，或之后明确建立的远端项目目录 |

Windows 的 WSL 与本机是否安装 Antigravity，不决定能否连接这台已有 Ubuntu。Windows 的 `D:\Agentswork\Codex\OpsRun` 也不会自动出现在 Ubuntu；需要代码时先确认远端目录和传输范围，不把整台 Windows 工作区复制过去。

## 第一步：直接验证 SSH

在 Windows PowerShell 执行：

```powershell
ssh.exe -T -o ClearAllForwardings=yes -o BatchMode=yes -o IdentitiesOnly=yes -o StrictHostKeyChecking=yes -o ConnectTimeout=20 agentmemory-hub 'hostname'
```

本轮返回 `siencloud-Jasper-Lake-Client-Platform`。默认别名带 3111/3113 转发；普通远端命令使用 `ClearAllForwardings=yes`，避免不需要的本地端口绑定导致整个连接失败。

若别名不可用，可使用已有私钥路径显式连接：

```powershell
$nasKey = Join-Path $env:USERPROFILE '.ssh/id_ed25519_agentmemory_nas'
ssh.exe -T -o BatchMode=yes -o IdentitiesOnly=yes -o StrictHostKeyChecking=yes -o ConnectTimeout=20 -i $nasKey siencloud@100.114.0.81 'hostname'
```

不展示私钥内容，不关闭主机校验。若沙箱立即报网络 Permission denied，而主机配置正确，应为该连接申请网络权限；不要据此判定 NAS 没有 SSH，也不要自行安装 WSL。认证失败、连接超时、端口绑定失败分别排查。

## 第二步：确认 Antigravity CLI 与模型

```powershell
ssh.exe -T -o ClearAllForwardings=yes -o BatchMode=yes -o StrictHostKeyChecking=yes -o ConnectTimeout=20 agentmemory-hub 'cd /home/siencloud && /home/siencloud/.local/bin/agy --help'
ssh.exe -T -o ClearAllForwardings=yes -o BatchMode=yes -o StrictHostKeyChecking=yes -o ConnectTimeout=20 agentmemory-hub 'cd /home/siencloud && /home/siencloud/.local/bin/agy models'
```

本轮确认 `agy` 可执行，帮助中包含 --model、--input-format、--output-format、--conversation、--print 和 acp。2026-12-02 的 `agy models` 退出码为 0，当前列表明确包含 `gemini-4-carbon-low`、carbon-medium/high、neon 与 hydrogen 系列；本文首轮仍采用 `gemini-4-carbon-low`，不是按名字推定价格或质量排名。以后运行前重新核实列表。

历史 11-24/25 成功使用 `gemini-4-carbon-low`；历史也列过 medium/high。用户关注额度，优先选择当前可用的低成本型号；未经需要不升级型号或重复提交。

## 第三步：通过 SSH stdio 与 Agent 对话

历史已验证的远端进程命令：

```sh
cd /home/siencloud && /home/siencloud/.local/bin/agy --model gemini-4-carbon-low --input-format stream-json --output-format stream-json
```

控制端用 Python subprocess 或等效客户端启动 `ssh.exe`，复用上述 SSH 参数，把这一整条远端命令作为一个参数传入；stdin/stdout 为 UTF-8 管道，stderr 单独记录。写入一行 JSON 后 flush，保持 stdin 打开：

```json
{"event":"user","message":{"content":"本轮具体任务，含范围、工具次数和输出限制"}}
```

逐行解析输出，等到 `event == "result"`，读取内层 result：

```json
{"event":"result","result":{"conversation_id":"...","status":"SUCCESS","response":"...","num_turns":1,"usage":{}}}
```

保存 conversation_id、status、response、num_turns 和返回的 usage；未返回的字段记缺失。下一轮在收到结果后再发。恢复时增加 `--conversation <已记录ID>` 并核对实际返回 ID，不使用 --continue 误接其他项目会话。

这是历史成功协议，本轮未发模型提示验证，不宣称完成了当前 Agent 协作。若格式变化，以本机帮助和实际输出为准。

## OpsRun 首轮协作任务模板

用户已要求接通协作，下一次可在核实模型后发一条短提示，不需要重复询问是否可以联系：

> 你协助 OpsRun 的迁移与设计审查。本轮只读、不运行或修改既有服务，不安装依赖。请确认当前工作目录，并对“容器故障诊断 Agent + 独立状态验收器”的最小边界提出最多 3 条风险。Windows 源码尚未传输，不能声称读过。最多使用 2 次必要的只读工具，回答不超过 400 字。工具权限不足时报告具体拒绝，不绕过。

不要因为 SSH 成功就让模型直接操作 Docker 或重启 NAS 服务。项目测试栈和动作范围仍按 OpsRun 草案确认。

## 超时、权限与重连

- 提示尚未发送即可安全重连；已经写入 stdin 后先检查对应 transcript，避免重复扣费或重复执行。
- 历史日志路径：`/home/siencloud/.gemini/antigravity-cli/brain/<conversation_id>/.system_generated/logs/transcript.jsonl`。只读当前会话，避免输出其他任务与敏感内容。
- 11-24/25 有 AgentMemory 的 memory_recall 被 Antigravity 在执行前拒绝的记录。SSH 连通、MCP 启用、具体工具获准是不同层级。不要使用全局放行或 --dangerously-skip-permissions 绕过。
- 已有 NAS 代理历史入口为 `http://127.0.0.1:7897`。仅在出现 Google/OAuth 网络错误时先核对服务，再考虑为 agy 进程设置 HTTP_PROXY/HTTPS_PROXY 与 NO_PROXY。不要自动切代理节点、更新订阅或修改系统网络。
- NAS 的 AgentMemory 历史入口为 `127.0.0.1:3111`，共用启动器 `/home/siencloud/.local/bin/agentmemory-mcp`。调用 Antigravity 本身不需要先把 Windows AgentMemory MCP 修好。

## 证据来源与状态

本机 `.ssh/config` 提供别名/用户/转发；11-24/25 历史交接记录提供 stream-json 协议、日志路径、额度与权限经验；2026-12-02 本轮 SSH 返回 hostname/Linux/AGY_EXECUTABLE_OK，`agy --help` 与 `agy models` 均退出 0。未发送模型提示，不计为本轮 Agent 对话通过。
