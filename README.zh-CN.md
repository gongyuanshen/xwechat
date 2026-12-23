<p align="center">
  <img src="frontend/public/logo.png" alt="xwechat Logo" width="160" />
</p>

<div align="center">

# xwechat

**纯个人兴趣开发、用于娱乐探索与技术学习的 Windows 微信 4.x 本地数据浏览、归档、导出与 AI 工作台**

[![Version](https://img.shields.io/badge/Version-2.0.0-0A7E5C)](https://github.com/gongyuanshen/xwechat/releases/tag/v2.0.0)
[![Platform](https://img.shields.io/badge/Platform-Windows%2010%20%2F%2011%20(x64)-0078D6?logo=windows&logoColor=white)](https://github.com/gongyuanshen/xwechat)
[![Python](https://img.shields.io/badge/Python-3.11+-3776AB?logo=python&logoColor=white)](https://www.python.org/)
[![Node.js](https://img.shields.io/badge/Node.js-22.12+-339933?logo=nodedotjs&logoColor=white)](https://nodejs.org/)
[![Vue.js](https://img.shields.io/badge/Frontend-Nuxt%204%20%2F%20Vue%203-4FC08D?logo=vuedotjs&logoColor=white)](https://vuejs.org/)
[![License](https://img.shields.io/badge/License-Personal%20Hobby%20Only-lightgrey)](#免责声明与严禁商用条款)

<p><a href="README.md">English</a> · <strong>简体中文</strong></p>

<br />

> **非商用声明**：本项目为**纯个人兴趣娱乐与技术研究学习产物**，**不涉及任何商业盈利、付费代装或收费服务**。严禁将本项目全部或部分代码用于任何商业牟利行为。

> **v2.0.0 原生 Hook 版——破坏性变更与风险边界说明**
>
> 从 **v2.0.0** 开始，`xwechat` 已移除旧版零注入 UIA（`standard`）与后台模拟点击（`minimized_silent`）发信模式（以及图片/文件发送和旧版 Laya 本地分类器），全面切换为基于 **Frida 原生 Hook 通道**（`src/wechat_decrypt_tool/native_send/`），用于后台文本发送、私聊原生引用、群聊 `@成员`、7 态发送回执及原生好友验证通过（`VerifyUser`）。
> - 本通道会对 `Weixin.dll` 执行短生命周期的 `frida` 内联挂钩与 `NativeFunction` 调用，**不包含任何反检测、过 `.text` CRC 校验或隐藏对抗逻辑**。
> - 进程注入与内联 Hook 存在真实的**账号风控、客户端崩溃及微信版本升级失效风险**（当前主要目标版本为 Windows 微信 `4.1.15.13`），内置 `frida` 二进制组件也可能触发 Windows Defender 或杀毒软件告警。
> - **v2.0.0 明确不支持发送图片与文件**（`/api/chat/send/image`、`/api/chat/send/file` 统一快速拒绝并返回 `HTTP 422 WECHAT_NATIVE_ATTACHMENT_UNSUPPORTED`，不回退至 UIA）。
> - **需要旧版零注入模拟点击版（v1.7.0）？** 旧版源码已完整归档在 [`archive/v1.7-uia`](https://github.com/gongyuanshen/xwechat/tree/archive/v1.7-uia) 分支，安装包与归档文档 `README-v1.7.0.md` 可在 [`v1.7.0` Release](https://github.com/gongyuanshen/xwechat/releases/tag/v1.7.0) 获取。

</div>

---

## 项目简介

**xwechat** 是一款非官方 Windows 桌面工具，用于整理、备份、检索、导出和分析你自己的微信 4.x 本地记录。项目由 Electron 桌面壳（`desktop/`）、Nuxt 4 / Vue 3 前端界面（`frontend/`）以及本地 Python 3.11 FastAPI 后端（`src/wechat_decrypt_tool/`）三层构成。

数据库解密、增量快照同步、应用密码锁、本地 OCR、本地语义检索与本地语音转文字均在本机运行。**“本地数据处理”不代表所有功能均无需联网**：配置远程 AI 服务（含 ChatGPT 订阅登录）时会向目标服务发送请求所需的分析材料；模型下载、可选公网检索、媒体拉取与外链打开同样需要网络连接。

本项目定位为个人记录查看、本地归档、技术研究与受控桌面工作台，**无法替代微信官方客户端**。

[v1.7.0 → v2.0.0 变更总览](#v170-到-v200-的主要变更) · [功能总览](#功能总览) · [快速开始](#快速开始) · [桌面工作台与应用锁](#桌面工作台新消息通知与应用锁) · [原生 Hook 发信与好友通过](#原生-hook-发信定时队列与好友通过) · [AI 与本地语音检索](#ai-服务agent辅助回复与本地语音检索) · [从源码运行](#从源码运行) · [Windows 打包](#windows-打包) · [已知限制](#已知限制) · [文档索引](#文档索引)

---

## v1.7.0 到 v2.0.0 的主要变更

`v2.0.0` 是一次跨代大版本重构，覆盖 **Phase A–D** 全量能力、**原生 Hook 发信重构**以及全栈防卡顿与交互治理。相较 `v1.7.0`，部分旧机制被主动移除，同时新增了大量核心能力。

### 相比 v1.7.0 已移除或停用的功能

| 移除 / 停用项 | v1.7.0 原有行为 | v2.0.0 当前行为 |
| --- | --- | --- |
| **`standard`（UIA 前台模拟点击）发信** | 激活微信窗口，借助 UI Automation（`uiautomation`）搜索会话并粘贴点击发送（`wechat_qt_ui.py`） | **已移除**（含 `uiautomation` 依赖与 `SendModeSettings.vue`），由 `native_send` 后台原生文本通道替代。 |
| **`minimized_silent`（最小化后台点击）发信** | 向已打开并最小化的微信窗口投递鼠标点击（`wechat_silent_send.py`） | **已移除**，由按精确 `wxid` / `@chatroom` 直接提交的后台原生发信替代，不再要求目标聊天保持打开。 |
| **图片与文件发送** | 通过 UIA 附件对话框发送 PNG/JPEG 图片与文件（`image_send_confirmation.py`） | **明确不支持**。`/api/chat/send/image` 与 `/api/chat/send/file` 直接返回 `HTTP 422`（`WECHAT_NATIVE_ATTACHMENT_UNSUPPORTED`），无 UIA 回退。 |
| **本地 Laya 意图分类器引擎** | 内置模型下载、导入、状态接口及本地分类运行时（`ai/insight_local*.py`、`ai/laya_runtime.py`） | **已移除**。聊天画像与消息意图识别统一使用 **设置 → AI 服务** 中配置的模型；历史记录仍在原账号内可读。 |
| **旧版 UIA / 静默发送文档与 v1.7 二开方案** | `docs/wechat-qt-send.md`、`docs/wechat-file-send.md`、`docs/silent-send-design.md`、`docs/custom-dev-roadmap.md` | **已归档**至 [`archive/v1.7-uia`](https://github.com/gongyuanshen/xwechat/tree/archive/v1.7-uia) 与 [`v1.7.0` Release](https://github.com/gongyuanshen/xwechat/releases/tag/v1.7.0)（附 `README-v1.7.0.md`）。 |

### v2.0.0 主要新增与升级

1. **Frida 原生 Hook 后台发信、定时队列与好友通过（Phase A + B4）**
   - 按精确 `wxid` / `@chatroom` 后台静默发送纯文本，不抢占微信窗口焦点或切换界面。
   - 新增私聊原生引用回复（`type=49, subtype=57`）、群聊 `@成员`（严禁 `notify@all`）、7 态双源发送回执、持久化 SQLite 意图账本（`outcome_unknown` 永不自动重发）、发送节奏限流与进程隔离熔断。
   - 新增定时发送与分段发送队列，支持离线恢复、人工复核与两阶段桌面提醒。
   - 新增通讯录原生好友验证通过（`VerifyUser`），支持填写备注与标签、提交前服务端实时重读 `FMessageTable` 与 `contact.db` 校验，以及 `contact.db` 结果恢复。
2. **纯本地密码应用锁与凭据保险库（Phase B6）**
   - 通过独立应用密码派生密钥，加密封存数据库密钥、图片密钥、AI 服务 API Key、MCP Token 与加密联系人记忆。
   - 提供独立沙箱化解锁窗与锁设置窗、空闲自动锁定、密码轮换、托盘锁定、冷启动锁定与后端 HTTP `423` 门禁，锁定时即时撤回敏感弹窗并遮罩系统通知历史。
3. **桌面壳体验、新消息通知、连接向导与内置 FFmpeg（Phase B1–B5）**
   - 新增按账号隔离的桌面新消息通知（联系人黑白名单、关键词过滤、免打扰、本地提示音、5 种浮窗位置、点击直达会话）。
   - 新增托盘静音/关闭策略、静默启动、全局快捷键、`Ctrl+K` 快速切换器、独立聊天弹出窗 / 媒体预览窗 / 合并转发查看窗、Win11 Mica / 液态玻璃 / 纯色材质切换与防休眠守卫。
   - 新增四步**连接与数据准备**向导（`/connection`）、已保存密钥验证、49 条本地错误码速查、脱敏诊断包导出、卡顿/性能采样器，以及内置 `ffmpeg-static`（`ffmpeg.exe`，GPL-3.0）完整性校验。
4. **增量快照同步、受保护保留清理（GC）与浏览体验升级（Phase C1–C2）**
   - 升级为按单库增量刷新与实时 WAL 捕获、受保护自动快照保留清理（GC）、联系人快照变更对比、桌面 Chromium 缓存清理，以及后台刷新时不打断历史翻阅与搜索的非打断提示条。
   - 新增**通话记录**页（`/calls`）；聊天页新增标准表情面板、按账号隐私模糊白名单、消息详情查看器、图片复制/媒体保存、`#接龙` 折叠展开、引用排版样式、群公告/置顶、两阶段会话详情抽屉与按发送者筛选；朋友圈新增日历、防删留存、多图键盘灯箱与互动记录；收藏、转账与红包、撤回记录补齐回跳原聊天锚点。
5. **导出增强、带引用会议纪要、年度总结范围与按客户端授权 MCP（Phase C2）**
   - 新增 WeClone CSV 与 JSONL 导出、可断点续传与定时执行的聊天导出任务队列、缺失附件诊断、带原文引用的 Word（DOCX）/ PDF 会议纪要，以及联系人 VCF / 标签 / 群成员导出与关系图谱。
   - **回声异境**年度总结新增自定义时间/会话范围、排除项配置与异步桌面 3D 截图 ZIP 打包。
   - MCP 接入新增按客户端独立授权范围、Token 轮换与一键复制客户端配置片段。
6. **统一 AI 服务、ChatGPT 登录、专家工坊与 AI 辅助回复系统（Phase D）**
   - 新增 Windows 系统浏览器官方 **Sign in with ChatGPT** 订阅登录、按功能/角色独立路由模型、用量趋势统计、等待任务面板以及本地回环与系统代理网络预检。
   - Agent 新增已保存会话组合、可视化摘要卡片、可选公网检索与**专家工坊**（4 套模板，审批规则不可被模型越权改写）。
   - 新增默认关闭的 AI 辅助回复闭环：按联系人/关系提取本地写作风格与盲测预览（D1）、加密联系人记忆与本地向量检索/密钥轮换（D2）、96 张内置策略卡 + 审阅导入话术包（D4）、7 天推荐线索匹配（D6），以及起草/独立审核分离、支持主人插话打断与人工审批的回复收件箱（D3）。
7. **全栈防卡顿与交互健壮性治理**
   - 将 67 个阻塞型 FastAPI 路由与 SSE 启动阶段扫描移出 asyncio 事件循环，避免外链图标、表情、解密、导出或管理接口拖死整站。
   - 统一中文输入法（IME）组合态 `Enter`/`Esc` 守卫、`Escape` 分层拦截与快捷键防穿透、以非阻塞 `<AppDialogHost>` 全面替代浏览器原生 `alert`/`confirm`/`prompt`、引入聊天会话真 LRU 缓存，以及统一各记录页卸载清理与应用锁隔离。

### 明确不纳入的架构红线

- **不做反检测 / 隐匿对抗**：不包含自定义 Frida 隐藏、`.text` CRC 绕过、内核驱动或安全/遥测函数挂钩。
- **不包含原生媒体 / 撤回 / 拒加好友 Hook**：`native_send` 不提供图片/文件/语音/视频发送、消息撤回、拒绝好友申请或修改联系人资料。
- **不原地修改或删除本地聊天库**：已验证快照严格只读不可变，绝不改写或删除解密后的聊天 SQLite 记录。
- **应用锁加密边界**：应用锁仅加密封存本地密钥、Token 与加密联系人记忆，**不加密磁盘上的解密聊天数据库与媒体文件**。

---

## 功能总览

下表对应当前 `v2.0.0` 源码功能；实际安装包能力请结合对应 Release 与验收边界区分判断。

| 功能模块 | v2.0.0 当前能力 |
| --- | --- |
| **连接、解密与导入** | 检测本机微信账号；四步**连接与数据准备**向导（`/connection`）；扫描、保存与验证数据库密钥及图片密钥；解密微信 4.x 本地数据库；预览并导入账号归档 ZIP 或已解密目录 |
| **增量快照与磁盘管理** | 多账号切换；按库增量快照刷新与实时 WAL 捕获；翻阅历史/搜索时的非打断更新提示条；受保护自动快照 GC；联系人快照变更对比；分类清理历史快照、检索索引与桌面缓存；[存储指南](docs/performance-storage.md) |
| **聊天浏览与检索** | 私聊与群聊浏览（图片、视频、语音、表情、引用、`#接龙`、合并转发等）；标准表情面板、按账号隐私模糊白名单、消息详情、图片复制/保存、群置顶、两阶段会话详情抽屉、发送者筛选、`Ctrl+K` 快速切换、日历热力图、独立聊天/媒体/合并转发窗口 |
| **原生发信与好友通过** | Frida 后台文本发送（按精确 `wxid` / `@chatroom`）；私聊原生引用与群 `@成员`（禁 `@所有人`）；7 态回执与持久化意图账本；定时与分段发送队列；通讯录原生 `VerifyUser` 通过好友（含备注/标签）；[架构设计](docs/native-hook-send-design.md) |
| **桌面外壳与应用锁** | 按账号桌面新消息通知（黑白名单、关键词、免打扰、提示音、5 种浮窗位置）；托盘静音/关闭策略、静默启动、全局快捷键、Win11 Mica / 液态玻璃外观、防休眠守卫；纯本地密码应用锁与凭据保险库（HTTP `423`）；错误码速查与脱敏诊断 |
| **统一搜索与文件中心** | 在聊天列表上方一次性搜索 7 组内容（消息、文件、联系人、图片 OCR 文本、本地资料、收藏、朋友圈）并精确回返原行；**文件**页支持附件浏览、文档正文提取与本地 RapidOCR；[搜索指南](docs/unified-search.md) |
| **本地资料夹、事项与时光机** | 按账号保存搜索条件（含滚动日期）、原消息、附件副本与可编辑 Agent 报告（支持 Markdown/HTML/DOCX 导出）；带原文依据的事项管理、日历视图、跟进窗口与桌面提醒；专题版本对比；跨年聊天时光机；独立应用资料备份与补回 |
| **联系人、通话、朋友圈与记录页** | 联系人（标签筛选、快照变更、VCF/标签/群成员导出、关系图谱、好友验证）；**通话记录**（`/calls`）；**朋友圈**（日历、防删留存、多图键盘灯箱、互动记录、全量/增量导出）；收藏、服务号、小程序、视频号与直播缓存、转账与红包、撤回记录（带回跳原聊天锚点） |
| **记录导出、会议纪要与年度总结** | 导出 HTML、JSON、JSONL、WeClone CSV、TXT、Excel；断点续传与定时聊天导出队列；带原文引用的 DOCX / PDF 会议纪要；完整账号归档；**回声异境**十章 3D 年度总结（自定义范围与排除项、PNG 海报、离线 HTML 与异步场景截图 ZIP） |
| **AI 服务、Agent 与辅助回复** | 支持 OpenAI 兼容、Claude Messages、Ollama、LM Studio 与 **Sign in with ChatGPT**；按功能路由、用量趋势与网络预检；DeepAgents Agent、已保存会话组合、可视化卡片、可选公网检索与专家工坊；个性化写作风格、加密联系人记忆、话术策略包、推荐匹配与默认关闭的审批收件箱 |
| **本地语义检索、OCR 与语音** | 本地语义检索（BGE / E5 ONNX + `sqlite-vec`）、内置 RapidOCR 3.10.0 CPU OCR、可选 NVIDIA CUDA / AMD DirectML 硬件加速；本地语音转文字（Zipformer CTC、Qwen3-ASR 0.6B CPU/GPU、Turbo）与批量音频/转写导出 |
| **MCP 接入** | 只读本地 HTTP MCP（`http://127.0.0.1:10392/mcp`），支持局域网开关、按客户端独立授权范围、Token 轮换、一键复制配置片段与配套 [MCP Copilot Skill](skills/wechat-mcp-copilot/SKILL.md) |

---

## 快速开始

### 获取桌面版安装包

前往 [Releases](https://github.com/gongyuanshen/xwechat/releases) 页面下载 Windows x64 安装包与 `SHA256SUMS.txt` 校验文件：

- **安装版**：运行 `xwechat-2.0.0-Setup.exe`，按向导选择安装目录。
- **便携版**：将 `xwechat-2.0.0-Setup.zip` 完整解压后运行目录内的 `xwechat.exe`，保持目录内全部资源文件完整。

桌面版已内置 Electron、打包后的 Python 后端（含 `frida`、`native_send` 脚本与配置、CPU 语音运行时、RapidOCR 3.10.0 CPU OCR 组件与权重）以及静态 `ffmpeg.exe`（`ffmpeg-static`，GPL-3.0），无需额外安装 Python、Node.js 或 FFmpeg。可选的 NVIDIA CUDA 与 AMD DirectML 硬件加速组件可在 **设置 → 高级设置 → 本地加速** 中管理（参见[加速范围与实测记录](docs/local-acceleration.md)）。语音转文字与本地语义检索的**模型权重需单独下载或导入**；Qwen GPU 语音模型另需 GPU 构建包。

> 安装包未做商业代码签名，且 `v2.0.0` 内置 Frida 二进制组件（`_frida.pyd` / 嵌入式 agent），Windows SmartScreen 或安全软件可能会提示风险。

### 首次连接本机微信数据

1. 保持桌面微信运行并登录目标账号，在首页点击 **检测本机微信** 或进入 **连接与数据准备**（`/connection`）向导。
2. 核对识别出的账号与完整 `db_storage` 绝对路径，扫描或手动填写并验证数据库密钥。
3. 拿到密钥后，先退出微信并完整复制该账号的 `db_storage` 目录（同时保留 `.db` 与对应 `-wal` 文件），再对该稳定副本执行标准解密，以保证跨库一致性。
4. 图片密钥、表情批量下载与语音转文字均为可选项，可先跳过直接进入聊天页。
5. 选择已解密账号即可浏览、检索或导出记录，按需在 **设置** 中启用 AI 服务、本地检索或应用锁。

打开聊天页后，已绑定源目录的账号会自动启动增量快照同步。当你向上翻阅历史消息或查看搜索结果时，后台同步不会强行拉回底部，而是显示非打断提示条供手动切到最新。**若绑定的是备份副本，同步仅监听该副本**；由无源路径归档导入的账号不会自动接收本机微信新消息。

### 导入与备份说明

- **导入已有备份**：在首页点击 **导入备份**（或 **更多 → 导入备份**），直接选择本应用导出的原始账号归档 ZIP（无需解压）、已解密账号目录或仅含单个账号的 `output` 根目录；同名已有账号会先自动备份。
- **账号归档 vs 应用资料备份**：**更多 → 备份微信账号** 用于备份微信数据库与媒体资源（不含密钥、源路径与应用配置）；**设置 → 备份应用资料** 用于独立备份并补回应用内产生的事项、资料夹、笔记、报告、已保存搜索、专题版本与引用附件副本（参见[备份指南](docs/application-data-backup.md)）。

---

## 桌面工作台、新消息通知与应用锁

### 应用锁与凭据保险库

在 **设置 → 应用锁** 中管理：

- 仅需设置本地应用密码，派生密钥用于加密封存数据库密钥、图片密钥、AI 服务 API Key、MCP Token 与加密联系人记忆。
- 采用独立沙箱化的 Electron 解锁窗与锁设置窗，支持空闲自动锁定、密码轮换、托盘锁定、冷启动锁定与后端 HTTP `423` 门禁。
- 锁定后立即撤回敏感浮窗/预览、遮罩系统通知历史并清空当前敏感视图，同时在解锁后恢复未发送草稿。
- **边界**：应用锁**不加密**磁盘上的解密聊天 SQLite 数据库与本地媒体文件。详见 [Phase B 交付记录（B6）](docs/phase-b-handoff.md#b6-password-only-lock)。

### 新消息通知、多窗口与诊断

- **设置 → 新消息通知**：按账号配置联系人黑白名单、关键词规则、免打扰时段、本地自定义提示音、5 种浮窗位置与点击直达会话。
- **设置 → 桌面与运行**：开机自启、关闭主窗口行为（最小化托盘/退出）、静默启动、全局快捷键与活跃任务防休眠守卫（仅在自动回复、定时发送或导出队列活跃时阻止系统休眠）。
- **设置 → 外观与材质**：浅色/深色主题、Win11 Mica / 纯色底层材质、液态玻璃交互键质感与引用排版模式。
- **多窗口协作**：支持独立聊天弹出窗、独立媒体预览窗、合并转发查看窗、`Ctrl+K` 快速切换会话与 `Ctrl+Shift+F` 全局搜索。
- **设置 → 诊断与性能**：内置 49 条错误码速查、卡顿/性能采样器以及自动剥离密钥/Token/聊天内容的脱敏诊断包导出。

---

## 原生 Hook 发信、定时队列与好友通过

`v2.0.0` 的手动发信、定时/分段队列、自动回复与好友验证通过均经由 `src/wechat_decrypt_tool/native_send/` 执行（通道状态可在 **设置 → AI 服务 → 自动回复** 查看）：

- **后台文本动作**：支持按精确 `wxid` / `@chatroom` 后台发送纯文本、私聊原生引用回复（`type=49, subtype=57`）与群聊 `@成员`（严格拒绝 `notify@all`），不激活或切换微信窗口。
- **离线 PE 结构化 ABI 解析**：从磁盘 `Weixin.dll` 的 `.pdata` 离线解析函数 RVA、虚表与回执栈帧布局，配合 `profiles/wechat4_catalog.json` 与 SHA-256 校验的 `profiles/manifest.json`；已在 Windows 微信 `4.1.15.13` 上完成 **52 / 52 全部锚点**离线验证。
- **失效关闭（Fail-Closed）安全链路**：
  - 每次提交前均通过独立纯 Python 子进程（`identity_probe_worker.py`）校验活跃 `db_storage` 文件句柄，并在 `Weixin.dll` 内存中双读当前登录 `wxid`。
  - 采用短生命周期 `attach → execute → drain → detach` 会话、SQLite 持久化意图账本（`outcome_unknown` **绝不**自动重发）、保守发送节奏限流，以及钩子排空失败时的进程 PID 熔断隔离。
  - 联动 7 个协程安全 Frida 回执钩子与本地解密快照观测，提供 7 态回执与人工复核。
- **定时与分段发送队列**：在聊天输入区直接安排单条或多段定时消息，支持按账号/会话隔离队列、离线恢复、异常转人工复核与两阶段提醒。
- **原生好友验证通过（`VerifyUser`）**：在 **联系人** 页审批好友请求并附带备注与标签；提交前由服务端实时重读 `FMessageTable` 与 `contact.db`（绝不信任前端传入 `ticket`），限制每小时最多 10 次并支持 `contact.db` 结果恢复。
- **附件明确不支持**：`/api/chat/send/image` 与 `/api/chat/send/file` 统一返回 `HTTP 422`（`WECHAT_NATIVE_ATTACHMENT_UNSUPPORTED`）。

详见 [原生 Hook 发送设计文档](docs/native-hook-send-design.md) 与 [G0 验收记录](docs/g0-acceptance.md)。

---

## 浏览、搜索、导出与年度总结

- **常驻栏与统一搜索**：通过 **更多 → 编辑常驻栏** 调整所有账号共用的侧栏顺序；在聊天列表上方输入关键词并回车即可检索[全部 7 组内容](docs/unified-search.md)，会话内用 `Ctrl+F`，**文件**页用于附件浏览与本地 OCR。
- **聊天与专项记录页**：提供标准表情面板、按账号模糊白名单（**设置 → 聊天与隐私**）、消息详情、图片复制/保存、`#接龙` 折叠、群置顶、两阶段会话详情抽屉、发送者筛选、**通话记录**（`/calls`）、**朋友圈**（日历、防删留存、多图键盘灯箱与互动），以及收藏/转账与红包/撤回记录回跳原消息锚点。
- **资料库、事项与时光机**：在 **更多 → 本地资料夹** 沉淀搜索条件、原消息、附件副本与可编辑 Agent 报告（支持 Markdown/HTML/DOCX 导出，见[指南](docs/personal-library.md)）；在 **更多 → 事项** 管理带原文证据的待办、日历与提醒（见[指南](docs/matters.md)）；在 **更多 → 聊天时光机** 跨年对照历史消息（见[指南](docs/time-machine.md)）。
- **记录导出与会议纪要**：支持 **HTML、JSON、JSONL、WeClone CSV、TXT、Excel**、带原文引用的 **Word（DOCX）/ PDF 会议纪要**、**更多 → 导出任务** 断点续传与定时导出，以及联系人 VCF/标签/群成员导出。归档 SHA-256 清单仅用于内容一致性校验；导出 API 另支持显式提供 32 字节密钥的 WEC1 整包加密。
- **“回声异境”年度总结**：在 **更多 → 年度总结** 中自定义时间范围、会话范围与排除项，生成默认匿名的 **PNG 海报**与**离线 HTML 归档**，桌面版支持异步单章或全十章 3D 场景截图 ZIP 打包。分享前请务必复核导出内容。

---

## AI 服务、Agent、辅助回复与本地语音/检索

### 统一 AI 服务与 ChatGPT 登录

在 **设置 → AI 服务 → 模型服务** 中配置：

- 支持添加 OpenAI 兼容接口、Claude Messages 接口、本地 LM Studio / Ollama，或通过 Windows 系统浏览器使用官方 **Sign in with ChatGPT** 订阅登录（登录、允许使用订阅额度、保存模型与授予单功能数据共享权限分步独立确认）。
- 支持全局默认文本/视觉/独立审核模型与按功能、按角色精细路由；内置**本地回环与系统代理预检**，并在 **用量记录** 与用量趋势面板查看上报消耗（账单请以服务商后台为准）。详见 [统一 AI 服务说明](docs/unified-ai-services.md)。

### Agent 与专家工坊

基于 **DeepAgents**，所有工具均为限定当前账号与授权范围的只读分析：

- 可从侧栏 **Agent**（支持全量可读会话、**已保存会话组合**、指定会话或**已保存专题版本**）或聊天页右侧 AI 面板发起。
- 支持关键词 + 本地语义联合检索、本地图片/OCR 与 TXT/Markdown/CSV/PDF/DOCX/XLSX/PPTX 附件理解、子任务编排、可视化摘要卡片、可选公网检索、原文引用预览与跳转、程序确定性统计，以及运行中追加指令、停止与断点恢复。
- **专家工坊**：内置 4 套模板，支持创建自定义任务专家，其人工审批规则不可被模型覆盖。

### AI 辅助回复系统与自动回复

在 **设置 → AI 服务 → 自动回复** 与聊天页辅助回复工作区管理（默认关闭）：

- **个人写作风格与盲测预览（D1）**：按联系人/关系提取历史发出的语气、停顿、用词与表情习惯，关联跨会话上下文并支持未发信前的草稿盲测预览。
- **加密联系人记忆（D2）**：人工审核入库的联系人记忆使用应用锁密钥加密落盘，支持本地向量召回、健康检查、快照与密钥轮换。
- **沟通话术包与推荐匹配（D4 / D6）**：内置 96 张沟通策略卡并支持审阅导入外部文档，支持显式配置的 7 天引荐线索匹配与可选独立审核。
- **回复收件箱与安全护栏（D3）**：按会话独立开启，起草与独立审核模型分离，支持主人插话即时打断与收件箱审批/撤回；不确定发送结果一律暂停该会话等待人工复核且永不自动重试，重启应用后需重新确认激活。
- **边界提示**：现有开发与隔离验收**不代表**可无人值守运行，启用前请阅读 [Phase D 交付记录](docs/phase-d-handoff.md) 与 [Phase D 前置审查](docs/phase-d-prerequisite-review.md)。

### 聊天画像与消息意图识别

在 **设置 → AI 服务** 中选定模型，并在聊天页工具栏打开 **聊天画像**。情绪、意图、亲密度倾向与 MBTI 均属实验性推断，请对照原消息核实。**意图识别**默认关闭、排除本人消息且需按账号/功能显式授权。（旧版 Laya 本地分类器已于 v2.0.0 移除。）

### 本地语义检索与本地加速

在 **设置 → AI 服务 → 本地检索** 下载并启用嵌入模型（BGE Small/Base 中文或 E5 Small 多语言 ONNX + `sqlite-vec`）进行后台增量索引。CPU 开箱即用；可选 NVIDIA CUDA（语义检索）与 AMD DirectML（语义检索与 OCR）硬件加速在 **设置 → 高级设置 → 本地加速** 统一管理（见[实测与验收边界](docs/local-acceleration.md)）。

### 本地语音转文字

在 **设置 → 语音转文字** 下载并选定模型后，可单条转写或在聊天页批量转写及导出 WAV/MP3 音频与文本：

| 模型 | 约下载体积 | 硬件与特点 |
| --- | ---: | --- |
| Zipformer CTC | 29 MB | 默认 CPU 模型，轻量适合低配设备与中英文短语音，输出无标点 |
| Qwen3-ASR 0.6B · CPU | 2.03 GB | CPU 运行，中文识别质量优先，建议 16 GB 内存 |
| Qwen3-ASR 0.6B · GPU | 1.58 GB | NVIDIA GPU，需配套 Qwen GPU 运行组件 |
| Turbo | 1.6 GB | 支持 CPU / NVIDIA GPU，兼顾转写速度 |

批量转写会保留微信原有转文字内容，并明确区分原生结果与本地转写来源。

---

## MCP 接入

在 **设置 → MCP 接入** 查看本地 HTTP MCP 地址（默认 `http://127.0.0.1:10392/mcp`，`Authorization: Bearer <Token>`）：

- 支持按需开启局域网访问、按客户端细粒度限制可访问账号/会话范围、Token 轮换、一键复制各客户端配置片段，并附带 [MCP Copilot Skill](skills/wechat-mcp-copilot/SKILL.md)。
- 全部 MCP 工具均为只读查询，绝不提供发信能力。请勿在公开配置或 Issue 中粘贴真实 Token。

---

## 从源码运行

### 环境要求与启动

需要 **Windows 10/11 x64**、**Python 3.11+**（`.python-version` 锁定 `3.11`）、**uv** 与 **Node.js 22.12+**。在仓库根目录执行：

```powershell
Set-Location <repo-root>

uv sync --locked --extra voice-transcription
npm --prefix frontend ci
npm --prefix desktop ci
npm --prefix desktop run verify:ffmpeg
npm --prefix desktop run dev
```

`dev` 会同时启动 Nuxt 前端开发服务（默认从 `3000` 端口起寻址）、Electron 与 FastAPI 后端（默认从 `10392` 端口起寻址），并自动配置内置 `ffmpeg-static` 路径。

如需加入 Qwen GPU 语音运行组件：

```powershell
uv sync --locked --extra voice-transcription --extra voice-transcription-gpu
npm --prefix desktop run dev:gpu
```

`dev:gpu` 仅针对语音转写 PyTorch/Transformers 依赖，并非 3D 页面显卡开关。若单独运行后端，可执行 `uv run --extra voice-transcription main.py`（默认接口文档在 `http://127.0.0.1:10392/docs`），独立后端模式需环境具备可用 FFmpeg 与 Node.js。

### 目录结构

```text
xwechat/
├── frontend/                   # Nuxt 4 / Vue 3 前端界面与公开前端测试
├── desktop/                    # Electron 主进程、应用锁界面、打包脚本与测试
├── src/wechat_decrypt_tool/    # FastAPI 后端、native_send（Frida）、AI/Agent、快照、媒体与年报
├── docs/                       # 架构设计、专题指南与分阶段验收记录
├── skills/                     # MCP 客户端配套 Skill
├── tools/                      # 离线 ABI 探针、校验脚本与公开 Python 测试（tools/tests/）
├── main.py                     # 源码模式后端入口
├── pyproject.toml              # Python 依赖与版本（2.0.0）
└── uv.lock                     # Python 依赖锁文件
```

### 常用校验命令

根目录 `tests/` 为本地私有 Python 回归套件，不包含在公开仓库中；公开用户可直接使用仓内自带的 `frontend/tests/`、`desktop/tests/` 与 `tools/tests/` 完成校验：

```powershell
# 校验内置 FFmpeg 完整性
npm --prefix desktop run verify:ffmpeg

# AI 运行时合成自检（不发起真实模型调用）
uv run --locked python tools/verify_ai_runtime.py

# 公开 Python 测试套件
uv run --locked --group dev --extra voice-transcription python -m pytest tools/tests

# 前端与桌面端自动化测试
npm --prefix frontend test
node --test (Get-ChildItem -LiteralPath .\desktop\tests -Filter *.test.cjs).FullName

# 桌面打包所需的静态前端生成
npm --prefix frontend run generate

# 可选：针对本机 Weixin.dll 执行只读离线 PE ABI 校验（零进程注入）
uv run --locked python tools/native_abi_probe.py --dll <Weixin-dir>\4.1.15.13\Weixin.dll --offline
```

若本机维护有私有根 `tests/` 目录，可另外运行：

```powershell
uv run --locked --group dev --extra voice-transcription python -m pytest tests
```

自动化测试、离线 PE 校验、真实模型推理、真实微信操作与 Windows 沙箱安装包验收分别验证不同层级，不可互相替代。

---

## Windows 打包

构建 Windows x64 安装版与便携 ZIP（基础 CPU 包，内置 `frida`、`native_send`、`ffmpeg.exe`、CPU 语音运行时与 RapidOCR 3.10.0 CPU 权重）：

```powershell
npm --prefix desktop run dist
```

如需构建含 Qwen GPU 语音运行组件的版本：

```powershell
npm --prefix desktop run verify:ffmpeg
npm --prefix desktop run build:icon
npm --prefix desktop run build:ui
npm --prefix desktop run build:backend:gpu
npm --prefix desktop run dist:fast
```

`dist:fast` 仅打包已生成的前后端产物，不会重新编译 UI 或后端。输出位于：

```text
desktop/dist/
├── xwechat-2.0.0-Setup.exe
├── xwechat-2.0.0-Setup.zip
└── win-unpacked/
```

CPU 与 GPU 构建共用输出文件名，请先保存一份产物再构建另一版本。发布前须保持 `desktop/package.json`、`desktop/package-lock.json`、`pyproject.toml`、`uv.lock` 与 `src/wechat_decrypt_tool/__init__.py` 版本号一致。打包脚本默认关闭代码签名并使用 `--publish never`，**不会自动发布到 GitHub**。

在不运行安装程序的前提下，逐字节校验 NSIS 安装包载荷（须使用绝对路径）：

```powershell
node tools/verify_windows_package_payload.cjs <path-to-7z.exe> <repo-root>\desktop\dist\xwechat-2.0.0-Setup.exe <repo-root>\desktop\dist\win-unpacked <new-report-dir>
```

---

## 数据目录与从 v1.x 升级

| 运行方式 | 默认数据目录 |
| --- | --- |
| Windows 全新安装版 | `%APPDATA%\xwechat`（默认输出在其 `output` 子目录） |
| 源码 Electron 开发版 | `%APPDATA%\wechat-data-analysis-desktop`（默认输出在其 `output` 子目录） |
| 独立 Python 后端 | 当前工作目录下的 `output` |

安装版优先复用 `%APPDATA%\xwechat`，若仅旧目录存在持久化状态则自动沿用 `%APPDATA%\wechat-data-analysis-desktop`。设置中指定的自定义输出目录与 `WECHAT_TOOL_DATA_DIR` / `WECHAT_TOOL_OUTPUT_DIR` 继续有效。详见 [桌面品牌与持久化目录说明](docs/desktop-brand-profile.md)。

**从 v1.x 升级到 v2.0.0**：

1. 安装或解压 `v2.0.0` 前，请先从系统托盘**彻底退出**旧版本。
2. **保留原有用户数据目录与已配置的输出目录**，已有解密账号无需重新解密。
3. 注意 `v2.0.0` 已移除 UIA / `minimized_silent` 发信、图片/文件发送与本地 Laya 分类器；若依赖这些旧功能，请留在 [`v1.7.0`](https://github.com/gongyuanshen/xwechat/releases/tag/v1.7.0)。

---

## 已知限制

- **微信版本与原生 Hook 风险**：面向 Windows 微信 4.x（`Weixin.dll`），离线 ABI（52/52 锚点）与实机记录基于 `4.1.15.13`；微信版本变化可能导致密钥扫描、库结构或 ABI 解析失效。内联 Frida 挂钩具有真实的账号限制与客户端崩溃风险，且不含反检测对抗。
- **不支持原生附件发信及其他动作**：`native_send` 不支持图片/文件/语音/视频发送、撤回消息、拒绝好友申请或修改联系人资料（图片/文件发送接口统一返回 `HTTP 422 WECHAT_NATIVE_ATTACHMENT_UNSUPPORTED`）。
- **快照同步时效性**：聊天默认读取已验证解密快照；增量刷新存在有限延迟，不提供跨库事务保证。
- **应用锁加密范围**：仅加密封存本地凭据与加密联系人记忆，磁盘上已解密的聊天 SQLite 库与媒体文件仍为明文。
- **WXGF 与平台**：仅支持 Windows x64；WXGF 解码通过独立子进程调用内置 `VoipEngine.dll`。
- **媒体与 3D 年报**：依赖图片密钥、本地原始附件、FFmpeg 与 WebGL 环境。
- **AI 准确性与辅助回复**：模型可能产生幻觉或误判，请对照原文核实引用与统计；不确定发送状态始终转人工复核且永不自动重发，重启后需重新启用，无人值守运行尚未通过整机验收。
- **只读专项页边界**：小程序、视频号、转账与红包、通话记录、撤回记录仅用于查看本地记录/缓存，不执行小程序或交易操作。

---

## 文档索引

`docs/` 目录包含英文架构/验收规范与中文功能指南：

| 文档 | 内容说明 |
| --- | --- |
| [原生 Hook 发送设计](docs/native-hook-send-design.md) | Frida 原生发信与 `VerifyUser` 架构、PE ABI 解析、回执、节奏限流与风险边界 |
| [工程改造路线图](docs/engineering-roadmap.md) | Phase A–D 改造规划、交付状态、显式排除项（C3）与验收边界 |
| [G0 验收记录](docs/g0-acceptance.md) · [G0 检查清单](docs/g0-windows-checklist.md) | 原生通道、消息/好友通过与受控自动回复实机记录 |
| [Phase B](docs/phase-b-handoff.md) · [Phase C](docs/phase-c-handoff.md) · [Phase D 交付记录](docs/phase-d-handoff.md) | 桌面壳与应用锁（B）、增量快照 GC 与导出（C）、AI 辅助回复系统（D）分阶段验收 |
| [Phase D 前置审查](docs/phase-d-prerequisite-review.md) | 考虑无人值守辅助回复前的前置条件与边界评审 |
| [Windows 安装包验收](docs/windows-installer-acceptance.md) | Windows 沙箱安装、升级、卸载与载荷校验记录 |
| [统一 AI 服务](docs/unified-ai-services.md) | 本地连接、ChatGPT 登录、模型路由、Laya 移除说明、用量与隔离边界 |
| [Windows 源码开发指南](docs/development-windows.md) | 开发环境、数据流、快照同步、导入导出与分阶段验收 |
| [聊天 Agent](docs/chat-agent.md) · [聊天 AI 工具](docs/chat-ai.md) · [聊天画像与标签](docs/chat-insights.md) | 独立 Agent、定时总结/提醒与画像/意图识别边界 |
| [本地语义检索](docs/local-semantic-search.md) · [本地硬件加速](docs/local-acceleration.md) | 嵌入模型、CPU/CUDA/AMD DirectML 加速、RapidOCR 与实测记录 |
| [AI 诊断](docs/ai-diagnostics.md) · [搜索 UI QA](docs/ui-search-qa.md) | 模型调用排查与界面搜索校验 |
| [本地资料夹](docs/personal-library.md) · [统一搜索](docs/unified-search.md) · [事项](docs/matters.md) · [时光机](docs/time-machine.md) · [应用资料备份](docs/application-data-backup.md) · [性能与存储](docs/performance-storage.md) | 个人知识管理与磁盘治理专题指南 |
| [年度总结画幅导出](docs/wrapped-frames.md) · [桌面品牌与数据目录](docs/desktop-brand-profile.md) | 3D 场景截图与持久化目录迁移规范 |
| [第三方声明](THIRD_PARTY_NOTICES.md) | 内置 FFmpeg（GPL-3.0）、Frida、RapidOCR、Lobe Icons、语音与检索组件开源许可声明 |

各专题文档记录于不同开发阶段，阅读时请区分记录日期、自动化校验、源码实测与打包成品实际边界。

---

## 问题反馈

反馈可复现问题时，请附带应用版本号（源码运行请附 40 位 `git rev-parse HEAD`）、Windows 与微信版本、复现步骤、准确发生时间以及覆盖故障前后至少一分钟的完整日志。

可在桌面端通过 **设置 → 高级设置 → 日志文件 → 打开日志** 获取日志（或在 **设置 → 诊断与性能** 导出脱敏诊断包）。上传前务必清除数据库密钥、Token、API Key 与敏感聊天内容，切勿上传微信数据库。

提交 PR 仅应包含与改动直接相关的源码、公开测试（`frontend/tests/`、`desktop/tests/`、`tools/tests/`）、依赖锁文件与必要公开资源；根目录 `tests/`、数据库、密钥、`.env`、模型权重、日志、缓存与打包产物应保留在本地。

---

## 免责声明与严禁商用条款

使用本项目前，请务必完整阅读并理解以下声明：

1. **项目性质**：本项目为个人兴趣、娱乐探索与技术学习研究产物，**非官方产品**，与微信所属公司及其关联主体无任何隶属、合作、授权或背书关系。
2. **严禁商业化与牟利**：
   - 本项目完全开源免费。**从未授权任何组织、团队或个人进行售卖、有偿代装、收费进群或商业定制服务**。
   - 严禁将本项目全部或部分代码用于任何商业盈利或变现用途。
3. **风险自担**：本项目按“现状（As-Is）”提供，不对持续可用性、稳定性及微信版本兼容性作任何明示或默示担保。因环境变动、协议变更、进程 Hook 或不当使用导致的数据损失、账号受限或其他后果，均由使用者自行承担全部责任。

---

## 致谢与技术参考

感谢以下开源社区项目与技术贡献者提供的启发与基础工作：

- **[LifeArchiveProject/WeChatDataAnalysis](https://github.com/LifeArchiveProject/WeChatDataAnalysis)**：本项目二次开发的上游基础，提供了原始微信 4.x 数据解析、年度分析实现与展示资产。
- **[tswawa/WechatVibe](https://github.com/tswawa/WechatVibe)**：聊天画像、情绪/意图及尝试性 MBTI 推断思路参考；本项目独立实现了对应服务、提示词与界面。
- **[hicccc77/WeFlow](https://github.com/hicccc77/WeFlow)**：本地聊天导出、媒体处理、年度报告与原生发送架构模式的参考项目。
- **[Alpha-zua/alpha-releases](https://github.com/Alpha-zua/alpha-releases)**（**Alpha**）：本地微信记录浏览、多格式与定时导出、朋友圈日历与防删除、应用锁、AI 助手与 MCP 集成等产品设计与功能的参考启发。
- **[xming521/WeClone](https://github.com/xming521/WeClone)**：`WeClone CSV` 训练数据聊天导出格式（`conversations/<chat>/messages_*.csv`、`users.json` 及图片目录布局）的上游格式规范与兼容参考。
- **[vuepont/ai-elements-vue](https://github.com/vuepont/ai-elements-vue)**：AI 对话界面按需引入的源码组件（来源、锁定提交与许可见[组件说明](frontend/components/ai-elements/README.md)）。
- **[hicccc77/Relink](https://github.com/hicccc77/Relink)**：深度关系分析 Agent 参考实现。

技术栈涵盖 Nuxt 4、Vue 3、Tailwind CSS 4、Three.js、Electron、FastAPI、SQLite、Frida 与 DeepAgents。第三方代码、素材、模型与运行组件的许可及归属声明（见 [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md)）均完整保留，不受本项目使用声明变更影响。
