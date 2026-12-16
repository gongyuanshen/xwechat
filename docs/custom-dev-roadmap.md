# `xwechat` 热门功能二次开发方案（面向公开模拟点击版）

> **适用基线**：[`gongyuanshen/xwechat`](https://github.com/gongyuanshen/xwechat) 公开仓库（`v1.7.0` / commit `bbc958c`，Windows 10/11 x64，零进程注入 + Windows 模拟点击发送版）。  
> **使用方式**：本文档按功能拆分为 4 个独立改造方向，既适合开发者手动按模块迭代，也适合直接把单个章节连同仓库源码一起交给 AI 编程助手（Cursor / Claude Code / Codex 等）分步实现。
>
> **合规与安全边界声明**：
> 1. 本方案仅面向个人兴趣学习、本地聊天记录整理与技术架构研究，严禁用于商业盈利、代装收费、私域营销或批量群发骚扰。
> 2. 涉及微信客户端底层交互的章节（方向 1）仅阐述模块分层、接口契约、状态机与风控护栏，**不提供现成进程注入脚本、二进制偏移或反检测方案**；开发者若自行探索底层通道，须自行承担客户端崩溃、版本失效与账号风控责任。
> 3. 任何自动化改造都必须保留本仓库既有的核心安全原则：**宁可停、不静默降级、不明发送结果永不自动重发、严格多账号隔离**。

---

## 目录

- [0. 公开仓库代码地图与 AI 协同开发约定](#0-公开仓库代码地图与-ai-协同开发约定)
- [方向 1：后台静默发送重构（解决模拟点击抢窗口）](#方向-1后台静默发送重构解决模拟点击抢窗口)
- [方向 2：定时发送与分段发送队列](#方向-2定时发送与分段发送队列)
- [方向 3：增量快照刷新与存储清理（GC）](#方向-3增量快照刷新与存储清理gc)
- [方向 4：AI 辅助回复进阶闭环（风格 / 记忆 / 审核 / 打断）](#方向-4ai-辅助回复进阶闭环风格--记忆--审核--打断)
- [附录：通用交付与回归验收清单](#附录通用交付与回归验收清单)

---

## 0. 公开仓库代码地图与 AI 协同开发约定

### 0.1 技术栈与本地运行命令

公开仓库采用三层结构：

- **前端 UI**：`frontend/`（Nuxt 4 / Vue 3 / Tailwind CSS）
- **桌面外壳与打包**：`desktop/`（Electron 主进程、IPC 与 PyInstaller 后端打包脚本）
- **本地后端**：`src/wechat_decrypt_tool/`（Python 3.11+ / FastAPI / SQLite / `sqlite-vec` / `deepagents`）

环境准备与日常验证命令（仓库根目录执行）：

```powershell
# 安装依赖并启动完整开发环境（Nuxt + Electron + FastAPI）
uv sync --locked --extra voice-transcription
npm --prefix frontend ci
npm --prefix desktop ci
npm --prefix desktop run dev

# 公开源码内置的自动化校验
uv run --locked python tools/verify_ai_runtime.py
npm --prefix frontend test
node --test (Get-ChildItem -LiteralPath .\desktop\tests -Filter *.test.cjs).FullName
npm --prefix frontend run generate

# 打包 Windows x64 安装包与便携 ZIP（不会自动发布到 GitHub）
npm --prefix desktop run dist
```

### 0.2 与 4 个改造方向直接相关的现有文件

开始任何改造前，先阅读下面对应的真实代码入口：

| 业务域 | 现有核心文件（公开仓库基线） | 当前职责 |
| --- | --- | --- |
| 应用生命周期与路由注册 | `src/wechat_decrypt_tool/api.py`<br>`src/wechat_decrypt_tool/ai/lifecycle.py`<br>`src/wechat_decrypt_tool/backend_entry.py` | FastAPI 路由注册、异常拦截（`WeChatBridgeError` 等）、后台服务启停与子进程 Worker CLI 入口 |
| 模拟点击发送与状态探测 | `src/wechat_decrypt_tool/wechat_ui_bridge.py`<br>`src/wechat_decrypt_tool/wechat_qt_ui.py`<br>`src/wechat_decrypt_tool/wechat_silent_send.py`<br>`src/wechat_decrypt_tool/image_send_confirmation.py`<br>`src/wechat_decrypt_tool/routers/chat_send.py` | `WeChatBridge`、`WeChatRateLimiter`、`standard` / `minimized_silent` 发送、`/api/chat/send*` 与 `/api/chat/suggest_reply` |
| 好友验证数据读取 | `src/wechat_decrypt_tool/routers/general.py` | 只读查询 `general.db` 中 `FMessageTable`（`GET /api/general/friend-verifications`） |
| 自动回复与共享 AI 存储 | `src/wechat_decrypt_tool/ai/auto_reply.py`<br>`src/wechat_decrypt_tool/ai/auto_reply_source.py`<br>`src/wechat_decrypt_tool/ai/storage.py`<br>`src/wechat_decrypt_tool/routers/auto_reply.py` | `AutoReplyService` 状态机与游标管理、`records` / `events` SQLite 持久化、`/api/ai/auto-reply/*` |
| 快照刷新与磁盘管理 | `src/wechat_decrypt_tool/snapshot_refresh.py`<br>`src/wechat_decrypt_tool/independent_snapshot.py`<br>`src/wechat_decrypt_tool/snapshot_registry.py`<br>`src/wechat_decrypt_tool/windows_wal_capture.py`<br>`src/wechat_decrypt_tool/storage_service.py`<br>`src/wechat_decrypt_tool/routers/storage.py` | 验证快照构建、SHM/WAL 已提交前缀捕获、原子指针切换（`_snapshot_current.json`）、`/api/storage` 与仅限 `search_index` 的清理 |
| 前端交互入口 | `frontend/components/SendModeSettings.vue`<br>`frontend/components/AutoReplySettings.vue`<br>`frontend/components/AiSettings.vue`<br>`frontend/components/StorageSettings.vue`<br>`frontend/components/chat/MessageInputWorkspace.vue`<br>`frontend/components/chat/AutoReplyControl.vue`<br>`frontend/pages/contacts.vue`<br>`frontend/composables/useApi.js` | 发送模式设置、自动回复面板、存储清理页、聊天输入框与接口封装 |
| 打包配置 | `pyproject.toml`<br>`desktop/scripts/build-backend.cjs` | Python 依赖（当前包含 `uiautomation==2.0.29`、`pefile`）与 PyInstaller 隐藏导入/数据文件打包 |

### 0.3 搭配 AI 编程助手的推荐做法

建议**每次只喂 1 个方向**，并在开工前附带以下约束提示词，能显著减少 AI 乱改旧架构或破坏安全边界的情况：

```text
请先阅读本仓库的 AGENTS.md 以及本文档「方向 X」列出的现有文件，理解当前调用链后再设计变更。
执行约束：
1. 尽量复用现有模块与 SQLite records 存储，保持结构扁平，不引入多余抽象层。
2. 禁止静默降级、隐藏异常或用空默认值掩盖坏数据；所有发送相关错误必须保留明确错误码并抛给现有前端提示。
3. 任何进入发送提交阶段但结果不明的操作，必须落盘为 needs_review/outcome_unknown，严禁自动重试。
4. 严格保持多账号隔离与隐私脱敏（日志中不打印聊天正文、密钥、Token、好友验证 ticket）。
5. 每完成一个子任务，运行对应自动化测试并明确区分“单元测试通过”与“真实微信环境验证”。
```

---

## 方向 1：后台静默发送重构（解决模拟点击抢窗口）

### 1.1 现状痛点与改造目标

公开仓库目前提供两种零注入发送模式（详见仓库内 `docs/silent-send-design.md` 与 `docs/wechat-qt-send.md`）：

- **`standard`（默认模拟点击）**：依赖 `uiautomation` 与 Win32 剪贴板/焦点切换，发送时会激活微信窗口并抢占键鼠焦点；按联系人展示名称搜索定位，遇到重名、改备注、锁屏或窗口遮挡时容易失败。
- **`minimized_silent`（最小化静默）**：通过临时 `WS_EX_NOACTIVATE` + UIA 写入 + 缓存坐标点击发送按钮避免抢焦点，但**无法自动切换会话**，只对微信当前已打开的单个会话生效，且不支持图片和文件。

**改造目标**：将发送底座从“依赖前台窗口和显示名”演进为“解耦可插拔的后台静默发送通道”，按精确 `username`（`wxid_xxx` / `xxx@chatroom`）投递，不抢占用户窗口焦点，并为私聊原生引用、群聊 `@成员`、以及好友验证通过预留统一能力。

### 1.2 两种技术路线取舍

| 路线 | 实现思路 | 优点 | 局限与风险 | 适合人群 |
| --- | --- | --- | --- | --- |
| **路线 A：保持零注入，优化隔离运行体验** | 不改底层模拟点击，通过独立 Windows 虚拟机 / 备用机 / 远程桌面会话运行，配合方向 2 的定时排队与更严格的会话标题二次校验 | 零进程注入、不依赖微信内部结构、继续支持图片与文件发送 | 仍需独占一个微信桌面会话，不支持多会话后台静默切换与原生引用/群 `@` | 只想稳定挂机、不愿承担底层适配与账号风控的开发者 |
| **路线 B：重构为后台原生调用通道** | 新增独立发送传输层（如基于运行时桥接 / 原生调用方式，参考开源社区如 `WeFlow` 的架构思路），直接按 `wxid` 在后台向微信主线程派发发送与好友验证请求 | 不抢占焦点、不切窗口、可多会话并发排队、可扩展私聊引用 / 群 `@成员` / 好友通过与服务端回执 | 强依赖具体微信 4.x 小版本，版本更新后需重新验证；存在真实的客户端崩溃与账号风控边界；通常暂不支持原生图片/文件发送 | 熟悉 Windows PE/进程模型与调试、仅限个人小号实验且愿意自行跟进微信更新的开发者 |

> 若选择路线 B，推荐先保留清晰边界：**不支持的能力（如图片、文件发送）直接在接口层以 HTTP `422` 显式拒绝并给出中文提示，绝不静默丢弃附件，也不偷偷回退到前台模拟点击。**

### 1.3 推荐架构设计与必须落地的 6 道工程护栏

```mermaid
flowchart TD
    UI["Vue 前端 (输入框 / 联系人 / AI 设置)"] -->|Local-Only HTTP| Router["FastAPI 路由 (chat_send.py / auto_reply.py / general.py)"]
    Router --> Service["统一发送服务 (Exclusive Action Queue)"]
    Service --> Pacing["节流与行为控制 (Pacing & Rate Limiter)"]
    Service --> Ledger["SQLite 持久化意图账本 (Idempotent Ledger)"]
    Service --> Driver["短生命周期通道驱动 (Driver)"]
    Driver -->|隔离超时子进程| Probe["账号-进程句柄探针 (Identity Probe)"]
    Driver -->|离线磁盘校验| Compat["版本与结构自检 (Offline PE / ABI Check)"]
    Driver --> Target["目标微信进程 (UI 主线程安全派发 + 只读回执观察)"]
    Service -->|双源核对| Snapshot["已验证解密快照 (Snapshot Registry)"]
```

如果采用路线 B，请把下面 **6 道工程护栏**作为硬性需求写进设计，避免出现“发错号、无限重发、把微信搞崩”的灾难性问题：

1. **进程与账号双重强绑定（不靠窗口标题猜账号）**
   - 单独拉起一个带硬超时的隔离 Python 子进程（可通过 `backend_entry.py` 新增子命令参数，确保 PyInstaller 打包后无需外部 `python.exe`），使用 Windows 系统句柄查询校验目标 `Weixin.exe` 实际打开的 `db_storage` 目录（核心库如 `message_0.db`、`contact.db`、`session.db`；好友验证额外校验 `general.db`）是否与当前选中账号严格匹配。
   - 在真正提交前再次核对目标客户端当前在线账号与所选数据账号一致，防止用户切号后误发。
2. **离线版本预检与零发送 `dry-probe` 自检**
   - 仓库已内置 `pefile`，优先在磁盘上对目标二进制做只读结构与指纹验证，把“不兼容的微信小版本”挡在运行之前，返回明确错误码（如 `422`）而非盲目调用。
   - 提供只读自检接口（如 `POST /api/chat/send/probe`），仅验证绑定、版本与环境准备状态，**不触发任何实际发送或好友通过**。
3. **单一互斥队列 + 线程/协程安全调度**
   - 手动发送、定时队列、自动回复和好友通过必须共享同一把进程级互斥队列，禁止两个发送会话并发附着或同时操作客户端。
   - 所有调用必须严格派发到客户端 UI 主线程执行；监听回执时注意 WeChat 4.x 内部协程切栈特性，采用只读、不改写原生返回栈的观测方式，避免客户端直接崩溃。
4. **持久化幂等账本 + 双源确认（宁可停，永不自动重发）**
   - 参考 `ai/auto_reply.py` 现有 `_claim_submission` 思路，把幂等下沉到发送服务层，使用 SQLite 记录每次发送意图：
     `queued -> submitted -> confirmed (local_queued / server_accepted / local_outgoing_observed) | rejected | outcome_unknown -> needs_review`
   - 在真正进入底层提交**之前**先落盘 `submitted`；提交后同时观察底层回执与本地解密快照（双源确认）。
   - 一旦超时、中断或拿不到明确回执，一律转为 `outcome_unknown` / `needs_review` 交由人工核对；FastAPI 启动恢复时，对上次残留的 `submitted` 记录同样标记为 `needs_review`，**严禁自动重发**。
5. **短生命周期会话与失败隔离（不强杀微信）**
   - 采用“发送时建立 → 排空确认安全 → 清理退出”的短生命周期模式，不维持常驻空闲注入，并设硬超时上限。
   - 若某次清理/排空失败，绝不强制卸载底层状态、也绝不终止微信进程；将该 `(pid, process_started_at)` 加入内存隔离名单，后续请求直接返回明确错误提示用户重启微信。
6. **行为节流与高危动作硬封禁**
   - 在现有 `WeChatRateLimiter`（3 秒重复内容围栏）基础上升级为完整节流层：
     - 单会话冷却 + 随机抖动；
     - 多段连续发送增加按字数计算的模拟打字延迟与随机浮动；
     - 全局滚动速率上限（如每分钟 / 每小时硬上限，不可配成无限）；
     - 好友通过单独限频（如间隔数秒 + 每小时上限）；
     - **底层硬封禁 `@所有人`（`notify@all`）与批量群发 API**。

### 1.4 公开仓库具体改动点清单

- **后端新建**：`src/wechat_decrypt_tool/send_transport/`（或 `native_send/`），拆分 `errors.py`、`models.py`、`identity_probe.py`、`ledger.py`、`pacing.py`、`service.py`（以及可选 `friend_service.py`）。
- **后端改造**：
  - `src/wechat_decrypt_tool/wechat_ui_bridge.py`：保留 `WeChatBridgeError` 等异常基类供全局处理；将 `send_message` / `send_controlled_text` / `probe_status` 委派至新发送服务（或按需彻底移除 `wechat_qt_ui.py`、`wechat_silent_send.py`、`image_send_confirmation.py` 及 `uiautomation` 依赖）。
  - `src/wechat_decrypt_tool/routers/chat_send.py`：`/api/chat/send` 扩展可选 `intent_id`、`quote`（私聊引用）、`mentions`（群 `@成员`），返回 `operation_id` 与确认级别；若新通道不支持图片/文件，`/api/chat/send/image` 与 `/api/chat/send/file` 直接返回 HTTP `422`；新增只读探测接口。
  - `src/wechat_decrypt_tool/routers/general.py`（可选扩展好友通过）：为 `GET /api/general/friend-verifications` 每条待处理记录补充确定性 `request_id` 与 `fingerprint`；新增 `local_only` 的 `POST /api/general/friend-verifications/accept`——提交前在服务端重新读取 `FMessageTable` 与 `contact.db` 校验凭据并禁止前端传入原始 `ticket`。
  - `src/wechat_decrypt_tool/api.py` 与 `backend_entry.py`：在 lifespan 注册启动账本恢复与退出清理；如有独立探针子进程，在 `backend_entry.py` 注册 CLI 分支。
  - `desktop/scripts/build-backend.cjs` 与 `pyproject.toml`：同步更新依赖和 PyInstaller 打包项。
- **前端改造**：
  - `frontend/components/SendModeSettings.vue`（及 `AiSettings.vue`）：更新为通道状态、风险提示与“只读通道检测（不发消息）”按钮。
  - `frontend/components/chat/MessageInputWorkspace.vue`：按 `account + username` 隔离草稿（防止切会话串草稿）；新增私聊引用预览栏与群聊 `@成员` 选择器；如禁发附件，给出清晰禁用提示。
  - `frontend/pages/contacts.vue`（可选）：在好友验证列表添加“通过验证”确认按钮与 `needs_review` 状态展示。
  - `frontend/composables/useApi.js`：同步更新发送与探测 API。

### 1.5 分阶段验收标准

1. **Mock 单元测试**：验证状态机、幂等防重发、崩溃恢复、`422` 附件拒绝、限流与禁 `@所有人`。
2. **离线与只读自检**：在真实微信运行但不发送消息的前提下，通过账号句柄绑定与只读探测。
3. **测试小号实测**：验证单条文本、私聊引用、群 `@成员`、以及模拟超时后的 `needs_review` 不自动重发。

---

## 方向 2：定时发送与分段发送队列

### 2.1 改造目标与前置说明

本方向**不强依赖方向 1**——你可以先基于公开仓库现有的 `WeChatBridge` 实现，等日后替换底层发送通道时直接无缝切换。

核心解决两个高频场景：
1. **定时发送**：设定在未来某个具体时间点（如明天早上 9:00）向指定会话发送消息，应用保持运行（含托盘运行）时自动触发。
2. **分段发送（Multi-part Burst）**：将较长的消息拆成多条短句，按自然间隔依次发送，且中途如果对方发来新消息或你自己手动回了消息，自动中止后续段落。

### 2.2 队列状态机与核心保护规则

```mermaid
stateDiagram-v2
    [*] --> scheduled: "创建定时任务（持久化到 SQLite）"
    scheduled --> cancelled: "用户主动取消"
    scheduled --> missed: "应用关闭/休眠导致错过触发宽限窗口"
    scheduled --> running: "到达触发时间且拿到全局发送锁"
    running --> completed: "全部段落发送完成"
    running --> partially_sent: "多段中途被对方/主人新消息打断"
    running --> needs_review: "单段进入提交阶段后结果不明或进程异常退出"
    running --> failed: "提交前预检失败（如锁屏/账号不匹配）"
    missed --> scheduled: "用户手动重新排期或确认立即补发"
```

必须落实的 5 条核心规则：

1. **持久化存储与账号隔离**：复用 `src/wechat_decrypt_tool/ai/storage.py` 的 `records` 表（新建 `kind="scheduled_send_job"`，按 `account` 隔离），重启应用不丢队列；账号删除时同步清理对应待发任务。
2. **错时绝不自动补发（`missed` 机制）**：若应用重启或电脑休眠唤醒后，发现任务的计划时间已超过宽限窗口（例如超过 5 分钟），**绝不自动发出去**，统一转入 `missed` 列表并提示用户决定“取消”或“手动补发”。
3. **两阶段状态与启动恢复**：应用启动时扫描上次异常退出留在 `running` 的任务：已进入发送提交阶段的段标为 `needs_review`（不重发），未提交的后续段暂停等待人工确认。
4. **分段发送的中途打断保护**：
   - 支持单条或多段内容列表（如最多 10 段），段与段之间插入拟人化随机等待（例如按字数计算 0.6s–3.5s 抖动）。
   - 从第 2 段开始，每段发送前先刷新该会话快照游标：若检测到**对方新发来消息**或**账号主人手动发出消息**，立刻停止后续段落，标记为 `partially_sent` 并记录精确进度（如 `sent_count = 1 / 3`）。
5. **共享全局发送互斥**：定时发送、手动发送与自动回复必须共用同一条发送互斥队列，避免两个入口同时抢占微信窗口或交错写入输入框。

### 2.3 公开仓库具体改动点清单

- **后端新建**：
  - `src/wechat_decrypt_tool/send_scheduler.py`：封装 `ScheduledSendService`（异步后台轮询/精准休眠循环、创建/编辑/取消/手动重试、`missed` 判定、分段发送与中断检测、重启恢复）。
  - `src/wechat_decrypt_tool/routers/scheduled_send.py`（依赖 `local_only`）：
    - `GET /api/chat/scheduled-sends?account=...&username=...`（按账号/会话查询待发、已错过与历史任务）
    - `POST /api/chat/scheduled-sends`（创建单条或分段定时任务，校验非空时间、未来时间戳、单段字数上限）
    - `PATCH /api/chat/scheduled-sends/{job_id}` / `DELETE /api/chat/scheduled-sends/{job_id}`（改期/取消）
    - `POST /api/chat/scheduled-sends/{job_id}/retry-missed`（人工显式确认补发或重排）
- **后端改造**：
  - `src/wechat_decrypt_tool/api.py`：注册 `scheduled_send` 路由。
  - `src/wechat_decrypt_tool/ai/lifecycle.py`：在 `start_services()` 调用 `get_scheduled_send_service().recover()` 并 `start()`；在 `stop_services()` 优雅 `stop()`。
- **前端改造**：
  - `frontend/components/chat/MessageInputWorkspace.vue`：在发送按钮旁增加“定时/分段发送”入口弹窗（新建 `frontend/components/chat/ScheduleSendPopover.vue`），支持设置触发时间、预览拆分段落、查看当前会话待发与 `missed` 任务并一键取消。
  - `frontend/composables/useApi.js`：补充定时任务增删改查 API。

### 2.4 验收标准

1. 创建 1 分钟后的单条与 3 段定时消息，到期按顺序发送、段间有间隔且无重复发送。
2. 3 段消息发出第 1 段后，用微信手动回一条消息或让对方发一条消息，第 2、3 段立即停止并显示 `partially_sent (1/3)`。
3. 关闭软件等待计划时间过去 10 分钟后再启动，任务状态变为 `missed` 且不会自动发出。
4. 在 `running` 态强行重启后端，重开后对应任务转为 `needs_review`，不再自动重发。

---

## 方向 3：增量快照刷新与存储清理（GC）

### 3.1 现状瓶颈分析

基于公开仓库 `snapshot_refresh.py`、`independent_snapshot.py`、`storage_service.py` 与 `routers/storage.py` 的现有实现，主要有两个长期使用痛点：

1. **每次有新消息都整库重解密**：`SnapshotRefreshService._run()`（`snapshot_refresh.py`）检测到 `_source_manifest(source)` 与上次不同后，会直接调用 `build_verified_snapshot(source, key, parent)` 把账号下全部数据库重新捕获并解密成一整套新代际。账号历史库体积达到数 GB 后，刷新耗时长、磁盘写入高。
2. **历史快照只增不减**：`storage_service.py` 目前把 `snapshots` 标记为“全部保留”，`POST /api/storage/cleanup` 的 `CleanupRequest.category` 仅支持 `'search_index'`，长期运行后 `output/verified_snapshots/generation-*` 会持续膨胀。

### 3.2 改造方案 A：按单库粒度的增量快照刷新

核心原则：**保留现有的“只读验证快照 + Windows SHM/WAL 已提交前缀捕获 + 原子指针切换”安全架构**，不回退到直连微信活库的 WCDB 路径，只把“全量重解”改为“变化库重解 + 未变库复用”。

1. **单库变更判定**：
   - 读取当前生效代际（`get_current_snapshot(account_dir)`）的 `manifest.json`，按数据库逻辑组（`<name>.db` 及其对应 `-wal` / `-journal`）整理出上一代指纹与 `capture_boundaries`。
   - 刷新时对源目录各子库执行 `_capture_scope` + 指纹/提交边界比对：区分 `changed_dbs`（如刚写入新消息的 `message_0.db`、`session.db`）和 `unchanged_dbs`（如长期未变的老分片 `message_1.db`、`sns.db` 等）。
2. **安全复用未变更子库**：
   - 创建新的临时候选代际目录 `generation-<uuid>`；
   - 对 `changed_dbs` 走现有解密与 `integrity_check` 完整校验；
   - 对 `unchanged_dbs`，在校验上一代目标文件仍存在、非符号链接（`_reject_link`）且内容校验无误后，优先通过同盘硬链接（`os.link`，不支持时退回文件复制）映射进新代际目录，并把它的原有诊断与校验信息沿用到新 `manifest.json` 中（标注 `reused_from_generation` 方便诊断）。
3. **原子发布与下游通知**：
   - 保持 `publish_snapshot(account_dir, result)` 原子更新 `_snapshot_current.json` 不变，保证所有读请求看到的一定是完整自洽的一代快照。
   - 若某子库结构异常、增量比对条件不满足或复用失败，自动回退为本次全量 `build_verified_snapshot`（并在日志中记录回退原因，不静默吞错）。
4. **防撤回归档衔接**：
   - 调整 `snapshot_archive.py` / `SnapshotRefreshService._archive()`，仅对本次 `changed_dbs` 中涉及消息表的数据库做增量防撤回归档扫描，避免每次刷新都重扫未变化的老分片。

### 3.3 改造方案 B：受保护的快照代际清理（GC）与存储管理扩展

1. **新建代际清理服务 `src/wechat_decrypt_tool/snapshot_retention.py`**：
   - 在账号元数据（或 `verified_snapshots` 索引记录）中维护该账号跟踪发布过的 `generation-*` 列表。
   - 定义严格的**受保护集合**（绝不删除）：
     1. `_snapshot_current.json` 当前指向的代际；
     2. 最近 `N` 个已发布代际（默认 `N = 3`，用于平滑过渡和回滚）；
     3. 当前正被 `snapshot_registry.py` 的活跃读租约（`_READ_LEASES`）或账号工作锁（`_ACCOUNT_WORK`）占用的代际；
     4. 未纳入发布追踪记录的陌生目录（防止误删用户手动放入的目录）。
   - **安全删除流程**：在持有发布锁检查受保护集合后，逐个校验目录非链接（`_check_ancestors` / `_reject_link`），再递归清理；若遇 Windows 文件占用锁，记录跳过并在下次 GC 重试，不中断当前同步。
   - **触发时机**：每次新代际成功发布且防撤回归档完成后异步触发一次轻量 GC；同时支持在设置页手动清理。
2. **扩展磁盘管理接口与前端界面**：
   - `src/wechat_decrypt_tool/storage_service.py`：在 `storage_summary()` 中区分“受保护快照”与“可回收历史快照”字节数；新增 `cleanup_old_snapshots(account)`，复用 `begin_account_work` 安全门控。
   - `src/wechat_decrypt_tool/routers/storage.py`：将 `CleanupRequest.category` 扩展为 `Literal['search_index', 'old_snapshots']`。
   - `frontend/components/StorageSettings.vue`：保留原有“清理搜索索引”区块，独立新增“清理可回收历史快照”卡片与二次确认，继续明确保护原数据库、媒体文件与资料夹副本。

### 3.4 可选附带增强：导出层体验升级

完成增量快照后，可以顺带在现有 `chat_export_service.py` 与 `chat_incremental_export.py` 上扩展高价值导出能力：
- **断点续传与任务队列持久化**：长导出任务支持暂停、恢复与按批次落盘，防止大群导出中断后重头再来。
- **扩展导出格式**：在现有 HTML/JSON/TXT/Excel 基础上，补充紧凑 JSON、适配本地微调的问答 CSV 格式，以及带原消息跳转引用的结构化会议纪要（DOCX/Markdown）。

### 3.5 验收标准

1. 向单个测试会话发送 1 条新消息触发刷新：日志确认仅重解发生变化的 `message_*.db` 与 `session.db`，历史未变分片走复用，端到端刷新耗时较全量明显下降。
2. 连续触发 10 次快照发布后，`verified_snapshots/` 中该账号跟踪代际数量稳定在受保护阈值（如 3 代）内，磁盘占用不再线性增长。
3. 在前台持续滚动聊天记录和执行搜索（持有读租约）的同时触发 GC，绝不删除正在被读取的快照目录，前台零 `FileNotFoundError` / `SQLITE_CANTOPEN`。
4. 在 `StorageSettings.vue` 执行“清理历史快照”后，当前聊天记录、防撤回记录、媒体与资料夹数据均完整可读。

---

## 方向 4：AI 辅助回复进阶闭环（风格 / 记忆 / 审核 / 打断）

### 4.1 现状基础（直接复用，避免推倒重写）

公开仓库的 `src/wechat_decrypt_tool/ai/auto_reply.py` 已经打好了非常扎实的地基，改造时应**直接在其上增量演进**：

- 已有每账号乐观锁配置（`version`）与单会话开关、群聊默认仅 `@我` 触发；
- 已有 2 秒静默 / 5 秒上限的消息批聚合防抖（`_schedule`）；
- 已有严格的提交前复核（`_verify`）、持久化单次提交锁（`_claim_submission`）、以及人工出站消息检测（`_check_outgoing`）；
- 已有 `needs_review` 人工复核与会话单独暂停/恢复闭环（`/api/ai/auto-reply/review`、`/resume`）。

当前的核心短板是：**所有联系人共用同一套全局提示词和单模型、无法记住跨天长期事实、没有“先审草稿再发”的半自动安全档、也缺乏独立模型二次复核**。

### 4.2 四个进阶子模块设计

#### 模块 4.1：独立复核模型 + “人工审批优先”执行档位

- **按会话配置执行档位**（扩展 `routers/auto_reply.py` 的 `SessionInput`）：
  - `manual_approval`（推荐默认）：模型生成草稿后停在 `awaiting_approval` 状态并推送提醒，由用户审阅/编辑后点击「批准发送」才进入提交阶段；可随时「撤回/放弃」。
  - `reviewed_auto`：起草模型生成草稿后，先送入**独立配置的复核模型（reviewer）**检查是否越界（如胡乱答应转钱、编造未发生的日程、泄露隐私、语气严重跑偏），复核通过才自动投递；复核拒绝或不确定则降级为 `awaiting_approval` 交人处理。
- **状态机与接口扩展**：
  - 在 `ai/auto_reply.py` 状态流中插入 `awaiting_approval`（位于 `generating` 与 `pending` 之间）；
  - 新增 `local_only` 接口：
    - `POST /api/ai/auto-reply/attempts/{attempt_id}/approve`（支持携带人工修改后的 `edited_draft`，模型本身无权跳过人工审批策略）
    - `POST /api/ai/auto-reply/attempts/{attempt_id}/withdraw`（撤回尚未进入 `submitting` 的草稿）

#### 模块 4.2：按联系人/关系的本地写作风格学习

- **新建 `src/wechat_decrypt_tool/ai/reply_style.py`**：
  - 复用 `ai/messages.py` 读取当前账号与指定联系人的历史对话（仅读取本人发言及成对问答，不混入其他联系人记录），离线提炼出结构化风格配置：称呼习惯、句长与分段节奏、语气/表情倾向、常见口头禅与边界规则。
  - 风格文档落盘在 `ai/storage.py`（`kind="reply_contact_style"`），**完全透明可手工编辑**。
  - 提供**“仅预览草稿（不发消息）”**接口，用户可在设置页输入假想来信测试风格效果，确认像自己说话后再应用到真实会话。

#### 模块 4.3：联系人长期记忆（向量检索 + 候选人工审核）

- **新建 `src/wechat_decrypt_tool/ai/contact_memory.py`**：
  - 复用仓库已安装的 `sqlite-vec` 与 `local_search/` 检索能力，按 `(account, session_id)` 隔离存储长期记忆条目（例如“对方对海鲜过敏”“项目下周三评审”“称呼对方为张哥”）。
  - **候选审核与防污染机制**：AI 从新消息中抽取的记忆先进入 `candidate` 队列，**不直接写入生效记忆**；用户在界面点「通过 / 修改 / 拒绝」后才参与后续回复检索。支持单条删除、快照备份与一键清空。
  - 若需要更高隐私保护，可结合 `cryptography`（仓库已有依赖）对本地存储的记忆正文与向量元数据做加密封装。

#### 模块 4.4：话术知识包、多段拆句与中途打断

- **话术卡片（可选知识库）**：新建 `kind="reply_knowledge_card"`，支持导入常见问答或自定回复模板（TXT/Markdown 切块后人工审核勾选启用），按账号开关并支持随时停用回滚；检索命中时作为参考素材注入 prompt，而非生硬照搬。
- **拆句与中途打断**：
  - 将 `AutoReplyBody` 从单一 `body: str` 扩展为兼容多段短句（如 `segments: list[str]`，保留总长度与非空校验），回复更符合微信真实分条发消息的习惯；
  - 联动方向 2 的分段发送与现有 `_check_outgoing`：若每发完一句后检测到对方又补发了新消息、或你自己亲自回复了消息，**立刻停止后续段落**并记录中断原因。

### 4.3 公开仓库具体改动点清单

- **后端新建**：
  - `src/wechat_decrypt_tool/ai/reply_style.py`（联系人风格提取、存储与预览）
  - `src/wechat_decrypt_tool/ai/contact_memory.py`（联系人长期记忆候选审核与隔离检索）
  - `src/wechat_decrypt_tool/ai/reply_reviewer.py`（独立复核模型判定与风险原因结构化输出）
  - `src/wechat_decrypt_tool/ai/reply_packs.py`（可选话术卡片导入、审核与启用开关）
- **后端改造**：
  - `src/wechat_decrypt_tool/ai/auto_reply.py`：在 `_execute()` 组装 prompt 前按 `(account, session_id)` 注入已审风格、已审记忆与启用卡片；接入 `reply_reviewer` 与 `awaiting_approval` 闸门；支持多段发送的中途打断。
  - `src/wechat_decrypt_tool/routers/auto_reply.py`：扩展配置 schema（`reviewer_model`、每会话 `approval_mode`）并新增草稿审批/撤回、风格预览、记忆审核与话术管理端点。
- **前端改造**：
  - `frontend/components/AutoReplySettings.vue`：增加复核模型选择器、每会话审批模式切换（人工审批 / 复核后自动）、联系人风格预览与记忆候选审核抽屉。
  - `frontend/components/chat/AutoReplyControl.vue`：在聊天页侧边/顶部直接展示待审批草稿，支持一键“修改并发送”或“撤回”。
  - `frontend/composables/useApi.js` / `useAiApi.js`：补充新增接口封装。

### 4.4 验收标准

1. **审批底线**：在 `manual_approval` 模式下收到触发消息，草稿停留在 `awaiting_approval`；点击「撤回」后确认从未调用底层发送接口。
2. **独立复核有效**：向测试会话发送高风险诱骗消息（如请求转账或套取隐私），复核模型将其拦截并转为人工审阅，不直接发送。
3. **严格隔离**：联系人 A 的风格和长期记忆绝不会出现在给联系人 B 生成的回复上下文中；切换账号后原账号数据不可见。
4. **中途打断与幂等**：多段回复刚发出第 1 句后由主人手动插话，剩余句子立即取消；发送阶段模拟异常仍严格停留在 `needs_review` 且不自动重发。

---

## 附录：通用交付与回归验收清单

每完成一个方向的改造，按以下四层分别记录验证结果，**不要把“单元测试通过”直接等同于“真实微信环境验收通过”**：

| 验证层级 | 推荐检查命令 / 动作 | 验证目标 |
| --- | --- | --- |
| 1. 静态与合成测试 | `uv run --locked python tools/verify_ai_runtime.py`<br>`npm --prefix frontend test`<br>`node --test (Get-ChildItem -LiteralPath .\desktop\tests -Filter *.test.cjs).FullName` | 验证路由契约、状态机、异常码、前端组件逻辑无回归 |
| 2. 构建与打包烟测 | `npm --prefix frontend run generate`<br>`npm --prefix desktop run dist` | 验证静态前端生成与 PyInstaller 打包未遗漏新模块、新依赖或数据文件 |
| 3. 真实本地数据只读检查 | 使用真实备份快照启动，运行搜索、刷新、GC、草稿预览与只读通道探测 | 验证不破坏既有账号目录、快照完整性与多账号隔离 |
| 4. 受控测试小号实测 | 使用非主力测试账号小规模实测发送、定时、打断与重启恢复 | 实测客户端交互边界、防重发与异常恢复行为 |
