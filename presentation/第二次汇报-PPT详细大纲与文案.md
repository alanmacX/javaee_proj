# Folio 第二次中期汇报 PPT 详细大纲与定稿文案（供 GPT 直接排版出稿）

## 给 GPT 的硬性制作要求（务必严格遵守）

1. **文案原样照搬，禁止自行润色和扩写**：本文件里每页给出的主标题、副标题、卡片文案、表格内容、图表节点文字均已定稿。不要擅自改写句子，不要加“赋能、闭环生态、范式、全面升级、重塑、保驾护航、显著提升、深度融合”这类空话和 AI 腔。
2. **数据与技术名词零篡改**：所有数字（5 种格式、6 个路由、41 个端点、13 个服务、19 个文档模块、10 个仓储模块、16 张表、15 项索引、8 项工具、329 项测试）与文件名、表名、接口路径必须一字不差保留。
3. **页数与结构锁定为 15 页**：严格按 P1–P15 一页一版制作，不合并、不拆页、不凭空加“目录页/过渡页/致谢页”。
4. **视觉风格统一**：
   - 比例 `16:9`，浅色干净的工程汇报风格（白/极浅灰底 `#F7F9FC`，深石板灰主文字 `#0F172A`，次级文字 `#475569`，科技蓝主强调色 `#2563EB`，辅助青色 `#0891B2` 与绿色完成态 `#16A34A`）。
   - 留白充足，字号层级清晰：页标题 24–28pt 加粗，卡片标题 14–16pt 加粗，正文/表格 11–13pt，代码与接口路径使用等宽字体。
   - 架构图、ER 图、流程图、甘特图必须用规整的矢量图形/色块/箭头绘制，禁止直接贴纯文本或字符画。

---

## P1 · 封面

### 版面布局
- 左右不对称封面，或上下居中偏左的极简工程风。
- 左上角放小标签：`题目 19 · 第二次中期汇报`。
- 中部放主标题、副标题和一句项目定位说明。
- 底部横向排列 4 项元信息卡片（命题单位、命题方向、小组成员、汇报阶段）。

### 直接使用的文案
- **顶部标签**：题目 19 · 第二次中期汇报
- **主标题**：基于大语言模型的文档理解与多源数据融合系统
- **副标题**：Folio · 总体架构、数据库与接口设计、核心闭环实现与测试验证
- **项目定位**：面向校园申报与多源材料复用场景的个人文档工作台，支持五种格式解析、逐字溯源填表、结构化提取入库、在线微调与指令化排版。
- **底部元信息**：
  - 命题单位：金陵科技学院（软件工程学院）
  - 命题方向：企业服务 + 智能计算（应用类）
  - 小组成员：23 组 · 高焱 / 蒋徐杰
  - 汇报阶段：第二次中期汇报

---

## P2 · 概述与第一次反馈修改说明（对应要求 1）

### 版面布局
- 左右分栏（左 38%，右 62%）。
- **左栏**：上下两张卡片，上面写“业务背景与目标用户”，下面写“核心目标与评测红线”。
- **右栏**：4 条横向编号改版卡片（`01` 到 `04`），重点呈现第一次汇报后的实质落地改进。

### 直接使用的文案
- **页标题**：概述与第一次反馈修改说明
- **副标题**：明确校园多源申报场景定位，完成架构分层、五格式核验与人机协同闭环改造

#### 左栏 · 卡片 1：业务背景与目标用户
- **痛点**：校园项目申报、竞赛报名与课程结题中，进展报告、成绩单、获奖清单、通讯录分散在 `DOCX / XLSX / MD / TXT / PDF` 中，人工跨文档翻找并抄录到新表格耗时且容易抄错。
- **目标用户**：高频整理多源资料并填报汇总表的校园师生、项目负责人及行政研发团队。

#### 左栏 · 卡片 2：核心目标与评测指标
- 覆盖三大模块：文档智能操作交互、非结构化信息提取入库、表格自定义数据填写与汇总生成。
- 关键指标：样本集填表平均准确率 `≥ 80%`，单文档响应时间 `≤ 90 秒`，提供异步智能识别分类接口。

#### 右栏 · 第一次汇报后的 4 项重点调整
- **01 · 前后端全面模块化分层重构**
  后端从单体脚本拆分为 `routers / services / documents / tools / storage` 五大模块包；前端拆分为 6 个领域模块，并新增 `test_architecture.py` 用 AST 静态检查守住单向依赖红线。
- **02 · 文档格式与核验能力补齐**
  新增 PDF 原件/解析文本切换与按页溯源；引入多槽位重复横线稳定定位、数值/币种/单位代数核验，以及 Excel 原始值与显示文本分离。
- **03 · 打通人机协同审阅与交付闭环**
  新增产物二维网格双击在线微调、版本历史发布、下载前残留占位符预检，以及任务异常中断后的持久收尾恢复机制（`/recover`）。
- **04 · 自动化回归测试大幅扩充**
  后端 pytest 用例由初版 11 项扩充至 **329 项**，覆盖文档解析写回、Agent 编排、存储恢复、接口校验与端到端验收。

---

## P3 · 系统总体设计：五层架构与前后端分层（对应要求 2）

### 版面布局
- 主体为一张**自上而下的五层架构图**（占版面 78%），右侧配一个独立窄栏标注外部依赖（OpenAI 兼容大模型 API）和架构守护红线（`test_architecture.py`）。
- 第 4 层内部左右并列两个子块（左侧 Agent 与工具，右侧文档引擎，箭头从左指向右）。
- 层与层之间用清晰的单向调用箭头并标注通信方式。

### 直接使用的文案
- **页标题**：系统总体设计：五层架构与前后端分层
- **副标题**：严格单向依赖与职责隔离，文档引擎和存储层完全解耦 HTTP 与前端

#### 五层架构图节点文案（自上而下）
1. **表现层 · `frontend/src`（React 19 + TypeScript + Vite）**
   6 大领域模块：`workspace`（导航与 Spotlight 搜索）、`conversation`（对话与 SSE 任务流）、`library`（幂等上传与异步分类）、`memories`（常用信息）、`preview`（网格微调与下载预检）、`settings`（模型与外观）。
   *向下连线标注*：`HTTP JSON (REST) / SSE (/stream)`
2. **接口路由与安全网关层 · `api.py` + `routers/`（6 路由 · 41 端点）**
   `request_boundary_guard` 中间件（Host 白名单 + 同源防 CSRF）· 4 类全局异常脱敏处理器 · Pydantic 参数校验 · `Depends(get_runtime)` 注入。
   *向下连线标注*：`Depends 注入调用（禁止直连 storage / tools）`
3. **业务服务与运行时层 · `services/`（13 模块）**
   运行时底座：`runtime`（目录独占锁/线程池/取消）、`task_completion`（持久收尾与忙锁重试）、`task_events`（事件推送）。
   领域编排：`tasks`、`classification`、`documents`、`artifacts`、`delivery`、`search`、`memory_candidates`、`provider`、`titles`、`trace`。
   *向下连线标注*：`提交编排任务 / 调预览与预检`（指向第 4 层）+ `读写业务状态与索引`（直通第 5 层）
4. **智能编排与文档引擎层（左右双引擎并列）**
   - **左块 · Agent 编排与工具（`agent.py` + `tools/`，12 子模块）**：Deep Agents 主 Agent + 2 个只读子 Agent（`evidence-reader` / `template-reviewer`）+ 4 道安全护栏 + 8 项自定义工具与逐字/数值/单位核验。*向右连接外部*：**OpenAI 兼容模型 API（DeepSeek 等）**。
   - **右块 · 纯文档引擎（`documents/`，19 模块）**：五格式结构化解析、网格预览、多槽位空位追踪、表头/合并区/公式保护写回、Word 中文东亚字体排版（无状态，零外部层依赖）。
   - *左右连线*：`Agent 工具调用文档引擎读写`；*向下连线*：`查询索引、记录事件与产物落盘`。
5. **数据持久化层 · `store.py` 门面 + `storage/`（10 模块）**
   SQLite WAL 模式（16 张表 · 15 项索引 · `search_fts` 全文虚拟表）+ 本地受管文件目录 + LangGraph SQLite Checkpoint。

#### 右侧小卡片 · 架构红线（自动化校验）
- `tests/test_architecture.py` 通过 AST 静态扫描强制校验：
- 禁止跨层/反向导入（`routers` 禁连 `storage/tools`，`documents` 完全独立）。
- `store.py` 保持纯门面，零 SQL 代码。
- 核心仓储公开方法首个业务参数强制为 `workspace`。

---

## P4 · 系统总体设计：模块划分与核心业务关系（对应要求 2）

### 版面布局
- **上半区（35%）**：一条横向 5 阶段业务流转链路图，底部画一条返回箭头表示“缺项补全 / 网格修订 / 同会话续填回环”。
- **下半区（65%）**：2×2 网格，放 4 张核心模块说明卡片，每张卡片标明对应代码目录、模块数量和上下游关系。

### 直接使用的文案
- **页标题**：系统总体设计：模块划分与业务协作关系
- **副标题**：围绕“资料入库 → 检索分类 → 编排核验 → 审阅交付”串联四大业务子系统

#### 上半区 · 横向流程链路
`① 五格式导入解析（分块 + FTS5 索引）` → `② 异步分类与结构读取（类型识别 + 模板结构）` → `③ Agent 编排与核验（主/子 Agent + 8 项工具）` → `④ 写回与版本发布（表头/公式保护 + 来源报告）` → `⑤ 审阅微调与交付（网格双击编辑 + 下载预检）`
- **底部回环箭头标注**：缺项补充资料或网格在线编辑 → 基于 `base_artifact_id` 续填或发布新版本

#### 下半区 · 4 张模块卡片（2×2）
- **M1 · 文档解析与排版引擎（`src/folio/documents/` · 19 模块）**
  统一解析 `DOCX / XLSX / MD / TXT / PDF`，为段落、表格和单元格生成稳定地址；写回时保护原表头、合并区域与公式，支持 Word 东亚字体排版与下载前占位符扫描。
- **M2 · 分域仓储与全文检索（`src/folio/storage/` · 10 模块）**
  将数据库基座、资料库、会话、任务、产物与提取、清理、检查点拆分为独立仓储；提供 WAL 事务、15 项显式索引与中文 trigram 全文检索。
- **M3 · Agent 编排与核验工具（`agent.py` + `tools/` · 12 模块）**
  主 Agent 搭配 2 个只读子 Agent 分工核对事实与模板；8 项工具覆盖读、搜、填、制表、提取、排版和记忆建议，内置逐字引用、币种符号和单位代数校验。
- **M4 · 工作区交互与交付前端（`frontend/src/` · 6 领域模块）**
  提供 Spotlight 全局搜索、SSE 实时执行轨迹、二维表格双击在线编辑、原文高亮回跳、版本切换和带草稿保存的下载预检流程。

---

## P5 · 数据库设计：核心实体关系 ER 图（对应要求 3）

### 版面布局
- 整页以一张清晰的 **ER 关系图** 为核心，按浅蓝、浅青、浅灰三个虚线框分三大域摆放实体卡片，避免连线交叉。
- 每个实体卡片只列出：表名、PK、关键 FK、2–4 个核心字段。
- 连线标注 `1 : N` 或 `1 : 1` 基数关系。

### 直接使用的文案
- **页标题**：数据库设计：核心实体关系（ER 图）
- **副标题**：以 `workspaces` 为逻辑租户根节点，划分为核心业务、全文检索与可靠性三大表域

#### 域一 · 核心业务域（8 张表）
- **`workspaces`**（根节点）：`PK id`、`name`
- **`documents`**（`workspaces 1:N`）：`PK id`、`FK workspace`、`name`、`role (source/template/archived)`、`path`、`blocks (JSON)`、`doc_type`、`data_types`、`summary`
- **`conversations`**（`workspaces 1:N`，可选关联 `documents.id` 与 `tasks.id`）：`PK id`、`FK workspace`、`template_id`、`origin_task_id`、`title`、`updated_at`
- **`tasks`**（`workspaces 1:N`，`conversations 1:N`）：`PK id`、`FK workspace`、`FK conversation_id`、`template_id`、`base_artifact_id`、`status`、`duration_ms`、`allow_memory`
- **`events`**（`tasks 1:N`）：`PK seq (AUTOINCREMENT)`、`FK task`、`kind`、`payload (JSON)`
- **`artifacts`**（`tasks 1:N`，自引用版本链 `base_artifact_id`）：`PK id`、`FK workspace`、`FK task`、`name`、`path`、`report (JSON)`
- **`extractions`**（`workspaces 1:N`，关联 `tasks` / `artifacts` / `documents`）：`PK id`、`FK workspace`、`task_id`、`artifact_id`、`field_name`、`field_value`、`data_type`、`quote`、`pending`、`source_task_id`
- **`memories`**（`workspaces 1:N`，`UNIQUE(workspace, label)`）：`PK id`、`FK workspace`、`document_id`、`label`、`value`
- **`classifications`**（`workspaces 1:N`）：`PK id`、`FK workspace`、`status`、`document_ids (JSON)`、`items (JSON)`

#### 域二 · 全文检索域（2 张表）
- **`search_blocks`**（`documents 1:N`）：`PK id`、`FK document_id`、`ordinal`、`address`、`text`、`search_text`
- **`search_fts`**（FTS5 虚拟表，与 `search_blocks` 行号对齐）：`scope`、`tokens`（`tokenize='trigram case_sensitive 1'`）

#### 域三 · 幂等与崩溃恢复域（5 张表）
- **`document_operations`** / **`task_operations`**：`PK (workspace, operation_id)`、`fingerprint`、`document_id / task_id`
- **`pending_document_imports`**：`PK (workspace, document_id)`、`path`
- **`pending_task_completions`**：`PK (workspace, task)`、`status`、`result`、`error`、`recovery_attempted`
- **`pending_cleanup`**：`PK (workspace, kind, target)`

---

## P6 · 数据库设计：核心表结构、索引与存储策略（对应要求 3）

### 版面布局
- **上半区（72%）**：一张紧凑的数据字典与索引核心表（4 列，8 行左右，按高频核心表精选展示，页脚注明完整共 16 张表、15 项索引）。
- **下半区（28%）**：横向 3 张小卡片，总结三大数据库工程策略（WAL + 事务上下文、部分索引与 JSON 表达式索引、幂等与崩溃恢复落盘）。

### 直接使用的文案
- **页标题**：数据库设计：核心表结构与 15 项索引策略
- **副标题**：SQLite WAL 模式支撑 16 张表与 15 项显式索引，兼顾检索效率、版本链查询与异常恢复

#### 上半区 · 核心表结构与索引清单
| 数据表 | 主键 / 关联键 | 核心字段 | 索引与约束设计 |
| --- | --- | --- | --- |
| `documents` | `PK id` · `FK workspace` | `name`, `role`, `path`, `blocks`, `doc_type`, `data_types`, `summary` | 部分索引 `documents_by_workspace WHERE role!='archived'`，过滤已归档资料 |
| `conversations` | `PK id` · `FK workspace` | `title`, `template_id`, `origin_task_id`, `updated_at` | `(workspace, updated_at)` 排序索引；`(workspace, origin_task_id)` 唯一部分索引 |
| `tasks` | `PK id` · `FK workspace, conversation_id` | `request`, `status`, `base_artifact_id`, `allow_memory`, `duration_ms` | 部分索引 `active_tasks_by_workspace_conversation WHERE status IN ('queued','running')` |
| `events` | `PK seq` · `FK task` | `kind`, `payload`, `created_at` | 联合索引 `task_events(task, seq)`，支持 SSE 断线后按 `after` 增量续拉 |
| `artifacts` | `PK id` · `FK task, workspace` | `name`, `path`, `report (JSON)` | JSON 表达式索引 `artifacts_by_base` / `artifact_continuations` 加速续填版本链 |
| `extractions` | `PK id` · `FK workspace, task_id` | `field_name`, `field_value`, `data_type`, `address`, `quote`, `pending`, `source_task_id` | 部分索引 `pending_extractions_by_task WHERE pending=1`，支持任务成功原子入账 |
| `search_blocks` / `search_fts` | `PK id` · `FK document_id` | `ordinal`, `address`, `text`, `scope`, `tokens` | FTS5 `trigram` 虚拟表支持中文短语与模糊匹配，按工作区隔离召回 |
| `*_operations` / `pending_*` | 复合主键 `(workspace, id)` | `operation_id`, `fingerprint`, `recovery_attempted` | 支撑上传/任务幂等重试、孤儿文件启动回收与失败任务显式收尾恢复 |

#### 下半区 · 3 张存储策略卡片
- **WAL 与事务管理**：启用 `PRAGMA journal_mode=WAL` 与 20s 锁等待，`Database.connect()` 上下文管理器统一提交或异常回滚。
- **精准索引裁剪**：大量使用条件部分索引（只索引活跃任务、未归档文档、待入账提取）和 `json_extract` 表达式索引，减小写入开销。
- **双轨一致性**：业务元数据、索引与来源报告存 SQLite，原件与生成文件存受管目录，模型对话状态由 LangGraph Checkpoint 持久化。

---

## P7 · 接口与交互设计：核心 REST API 清单（对应要求 4）

### 版面布局
- 一张结构规整的 5 列汇总表格（按 6 个 Router 分组，突出方法、路径、核心参数、返回值与状态码），表格上方放 3 个小指标胶囊：`6 个 Router`、`41 个端点`、`OpenAPI /docs 自动生成`。

### 直接使用的文案
- **页标题**：接口与交互设计：核心 REST API 清单
- **副标题**：覆盖 6 大路由模块共 41 个端点（路径中 `{w}` 表示 `workspace_id`）

| 路由模块 | 方法 | 核心请求路径 | 主要请求参数 | 返回值与状态码 |
| --- | --- | --- | --- | --- |
| `workspaces` (4) | `GET / POST` | `/health` · `/api/workspaces` · `/api/workspaces/{w}/search` · `/api/workspaces/{w}/seed` | `name`、`q`、`limit` | `200 / 201`；服务状态、全局检索分组结果、幂等导入校园演示集 |
| `documents` (9) | `GET / POST / PATCH / DEL` | `/api/workspaces/{w}/documents[/{id}][/download]` · `/api/workspaces/{w}/classify[/{job_id}]` | `file`、`role`、`operation_id`、`document_ids` | `200 / 201 / 202`；幂等上传、原件下载、异步分类提交（分类中禁删返回 `409`） |
| `extractions` (3) | `GET / DEL` | `/api/workspaces/{w}/extractions[/{id}]` · `/api/workspaces/{w}/extractions/export` | `extraction_id` | `200`；提取台账查询/删除，导出规范 `.xlsx`（保留前导零与来源轮次） |
| `conversations` (9) | `GET / POST / PUT / DEL` | `/api/workspaces/{w}/conversations[/{id}][/title]` · `/artifacts/{id}/conversation` · `/memories[/{id}]` | `limit`、`before`、`label`、`value` | `200 / 201`；游标分页对话历史、产物派生会话、常用信息管理 |
| `tasks` (13) | `GET / POST` | `/api/workspaces/{w}/tasks[/{id}]` · `/{id}/stream` · `/{id}/events` · `/{id}/cancel` · `/{id}/recover` · `/{id}/file-confirmation` · `/{id}/memory-confirmation` | `request`、`operation_id`、`base_artifact_id`、`allow_memory`、`after` | `202 / 200`；异步任务提交、SSE 实时轨迹、增量轮询、取消、崩溃恢复与人工确认 |
| `tasks` 产物接口 | `GET / POST` | `/api/workspaces/{w}/artifacts/{id}` · `/{id}/download` · `/{id}/download-check` · `/{id}/edit` | `edits (address, value, slot_index)`、`resolved_missing` | `200 / 201`；网格与来源报告预览、下载前占位符预检、在线修订发布新版本 |
| `settings` (3) | `GET / PUT / POST` | `/api/settings` · `/api/settings/models` | `base_url`、`model`、`api_key` | `200`；模型配置读写与可用模型拉取（密钥只写不回显） |

---

## P8 · 接口规范、安全控制与关键页面交互（对应要求 4）

### 版面布局
- 左右两栏（左 48%，右 52%）。
- **左栏**：上下两块，上块写“统一返回格式与语义化错误码”，下块写“权限控制与安全边界”。
- **右栏**：关键页面与接口交互时序/联动说明（建议配 2 张系统实景截图占位框，标注“截图 1：网格在线修订与来源回跳”“截图 2：下载预检与留空确认”，旁边配简洁交互步骤）。

### 直接使用的文案
- **页标题**：接口规范、安全控制与关键页面交互
- **副标题**：同步直返与异步 202 分流，多层安全边界保障，前端共享草稿串联编辑与下载

#### 左栏 · 上块：统一返回格式与错误处理
- **响应约定**：同步读/写直接返回结构化 JSON（`200 / 201`）；耗时任务（`/tasks`、`/classify`）立即返回 `202` 与 `{id, status}`，前端通过 `/stream`（SSE）或 `/events?after=seq` 实时追踪进度。
- **统一错误体**：全站采用 `{"detail": "..."}` 结构；`403` 拦截非法 Host/跨站请求、`404` 资源不存在、`409` 会话忙碌或分类锁定、`422` 参数校验失败（`RequestValidationError` 脱敏仅返回 `type/loc/msg`，绝不回显密钥或正文）。

#### 左栏 · 下块：权限控制与安全边界
- **工作区强隔离**：本地工作台免账号登录，全链路读写强制按 `workspace` 过滤，跨工作区 ID 无法越权访问。
- **请求边界守卫**：`request_boundary_guard` 校验 Host 白名单，对所有写请求校验 `Sec-Fetch-Site` 与同源 `Origin`。
- **密钥与注入防护**：API Key 仅落盘 `data/provider.json`，接口与日志零回显；Prompt 明确将文档文本限定为纯数据，防 Prompt 注入；常用信息写入需前端显式勾选授权或二次确认。

#### 右栏 · 关键页面与接口交互说明
- **交互 1 · 审阅与在线微调**：预览弹窗调 `GET /artifacts/{id}` 渲染二维表格与来源报告；点击引用直接高亮原文位置并支持返回；双击单元格修改后调 `POST /artifacts/{id}/edit` 发布新版本，保留旧版可切换对比。
- **交互 2 · 共享草稿与下载预检**：点击下载先自动提交未保存草稿，再调 `GET /artifacts/{id}/download-check` 扫描实际文件残留的明确占位符；有残留时可一键跳转补填，或确认“保留占位符下载”触发 `GET /artifacts/{id}/download`。
- *（排版提示：此处预留 2 个截图框，分别放产物网格预览截图和下载预检弹窗截图）*

---

## P9 · 核心业务实现（一）：多源填表、核验与修订交付闭环（对应要求 5）

### 版面布局
- **上方（30%）**：一条清晰的 5 步横向闭环流程图。
- **下方（70%）**：左栏讲“核心实现链路与工具协作”，右栏放 3 张“防错与保真关键技术点”卡片（突出硬核工程细节）。

### 直接使用的文案
- **页标题**：核心业务实现（一）：多源填表与人机修订闭环
- **副标题**：资料索引 → 结构读取 → 逐字溯源填表 → 缺项与在线微调 → 下载预检交付

#### 上方 · 5 步闭环流程
`1. 解析入库（五格式分块 + FTS5）` → `2. 查证与读表（search_sources + read_document）` → `3. 溯源写回（fill_template + 逐字/数值核验）` → `4. 审阅补全（网格双击微调 / base_artifact_id 续填）` → `5. 预检交付（download-check 扫描 + 成品导出）`

#### 下方左栏 · 实现思路（`tools/write.py` · `documents/` · `services/artifacts.py`）
- **结构先读后写**：调用 `read_document(include_structure=true)` 获取表头行、可写起始行、合并区与公式区，复杂模板自动委派只读子 Agent `template-reviewer` 核对坐标。
- **多模式统一写回**：`fill_template` 同时支持小表单 `patches`、多行清单 `batches`、Excel 源区域直读及 `base_artifact_id` 同会话增量续填。
- **引用强校验**：每项写入值必须附带 `document_id + address + quote`，服务端逐字核对原文存在性，并禁止引用目标模板自身。
- **闭环结案**：缺失或存在冲突的字段写入 `missing_items`；人工在网格双击修订或续填后，必须通过**最终文件回读一致**才自动转入“本轮已解决”。

#### 下方右栏 · 3 项关键保真机制
- **多槽位稳定定位（`slots.py`）**：Word 同段或同格出现多个重复横线时，按原待填表的原始 `slot_index`（从 0 起）绑定，多轮续填与人工修订绝不重新编号。
- **表头、合并区与公式保护**：严禁覆盖原表头与公式单元格；Excel 写回后自动标记 `fullCalcOnLoad / forceFullCalc`，打开后由 Excel 自动重算（如 `=AVERAGE(E6:E7)`）。
- **Excel 原值与显示值分离（`xlsx_display.py`）**：抄录编号 `002041`、百分比 `95%` 默认保留显示文本；参与算术推导时显式使用 `value_mode="raw"`（如 `0.95`），无法解析的格式如实降级提示，绝不瞎猜。

---

## P10 · 核心业务实现（二）：信息提取入库与智能排版/汇总制表（对应要求 5）

### 版面布局
- 左右等宽双栏（左 50%，右 50%），每栏顶部放一条紧凑 4 步小流程图，下方列 3 条具体实现机制。

### 直接使用的文案
- **页标题**：核心业务实现（二）：提取入库与排版制表闭环
- **副标题**：覆盖非结构化关键信息核验入账、无模板汇总制表与指令化 Word 中文排版

#### 左栏 · 闭环二：非结构化文档分类、提取入库与台账导出
- **小流程图**：`导入初判元数据` → `POST /classify 异步细化` → `save_extraction 核验入账` → `GET /extractions/export 导出台账`
- **异步智能分类（`services/classification.py`）**：上传时先按规则识别文档类别与数据类型；调用 `/classify` 返回 `202` 结合模型细化摘要，同批资料在途任务自动复用，避免重复调用。
- **严格数值与单位核验（`values.py / quantities.py / units.py`）**：直接抄录核对完整数值边界；金额正负号与前后置币种作为同一证据区间校验，不把退款负号抄成正数；算术推导核对加减同单位与乘除单位代数，不能核验时列入待补项。
- **原子入账与溯源导出**：提取记录先以 `pending=1` 暂存，随任务成功原子提交；保存 `source_task_id` 区分执行轮次，导出 `.xlsx` 保留数值类型、布尔值及文本前导零。

#### 右栏 · 闭环三：指令化中文排版与无模板汇总制表
- **小流程图**：`自然语言指令` → `定位段落/跨源检索` → `edit_document / generate_table` → `版本对比与预览下载`
- **Word 中文精细排版（`documents/docx_edit.py`）**：支持 `.docx / .md / .txt` 局部按地址替换与全文替换（覆盖正文、页眉、页脚与嵌套表格）；支持中文字体 `w:eastAsia` 映射（黑体/宋体/微软雅黑）、字号、加粗/斜体/下划线、对齐、多倍行距与首行缩进。
- **连续编辑版本链**：支持传入 `base_artifact_id` 在上一轮生成文件上持续修改，保留完整前后对比预览与历史版本。
- **无模板汇总制表（`generate_table`）**：无预设模板时，直接按要求从多源资料聚合并生成列宽自适应的 `.xlsx` 或 `.docx` 汇总表，数值列通过 `cell_sources` 逐列绑定原文依据。

---

## P11 · 企业级 Web 工程机制映射（对应要求 5：Spring 技术点说明）

### 版面布局
- 顶部一行简短说明（解释为何采用 Python FastAPI 生态而非 Spring Boot）。
- 主体为一张清晰对照表（3 列：任务书 Spring 技术点 / 本项目实际实现 / 代码落地细节），覆盖 8 项核心企业级工程能力。

### 直接使用的文案
- **页标题**：核心技术点：企业级 Web 工程机制等效落地
- **副标题**：为原生集成 Deep Agents 编排与 Python 文档库，后端采用 FastAPI 分层架构完整实现 Spring 同等工程机制

| 任务书 Spring 技术点 | 本项目实际实现 | 具体落地细节与代码位置 |
| --- | --- | --- |
| Spring Boot / MVC 分层 | FastAPI + `APIRouter` | 6 个路由控制器 → 13 个 Service → 10 个 Storage，`api.py` 统一挂载与托管静态前端 |
| 依赖注入（IoC / DI） | FastAPI `Depends` | `routers/dependencies.py` 通过 `RuntimeDep` 统一注入运行时与存储上下文 |
| Spring Data JPA / MyBatis | 分域仓储 + SQLite WAL | `store.py` 纯门面聚合 `storage/` 10 模块，隔离 SQL 与业务逻辑 |
| 声明式事务管理 | ContextManager + Checkpoint | `Database.connect()` 统一提交/回滚；任务级状态由 LangGraph Checkpoint 持久化 |
| Bean Validation 参数校验 | Pydantic v2 + 工具校验 | 请求模型、`tools/models.py`、`documents/validation.py` 执行强类型与边界校验 |
| 全局异常处理 | FastAPI ExceptionHandler | `api.py` 统一映射 `404/409/422`，校验异常脱敏防止泄漏密钥与文档原文 |
| 拦截器 / 过滤器与安全 | HTTP Middleware + 进程锁 | `request_boundary_guard` 校验 Host 与同源 CSRF；`runtime.py` 持有数据目录独占锁 |
| 异步任务与容错恢复 | 线程池队列 + SSE + 幂等 | `202` 异步任务、`/stream` 推送、`/cancel` 取消、`pending_task_completions` 支撑 `/recover` |

---

## P12 · 已完成功能清单与现场演示方案（对应要求 6）

### 版面布局
- **左栏（62%）**：功能完成状态表（4 列：功能模块、状态徽章、演示入口、核心能力简述）。
- **右栏（38%）**：上下两张卡片，上面写“演示环境与账号说明”，下面写“本次现场演示的 2 条核心闭环剧本”。

### 直接使用的文案
- **页标题**：已完成功能清单与现场演示说明
- **副标题**：核心业务功能全部落地可运行，剩余性能压测与打包项按计划推进

#### 左栏 · 功能完成状态表
| 功能模块 | 状态 | 演示入口 | 核心能力说明 |
| --- | --- | --- | --- |
| 五格式解析与校园演示种子 | 已完成 | 工作台 → 载入校园演示资料 | 一键导入 4 份校园资料 + 2 份申报模板，支持 PDF 原件/文本切换 |
| 异步智能文档分类识别 | 已完成 | 资料库 → 智能分类 | 自动提取结构元数据，支持 `202` 异步模型细化与在途任务复用 |
| Word / Excel 模板自动填写 | 已完成 | 工作台 → 选模板发指令 | 逐字溯源、保护表头/合并区/公式、多槽位定位与同会话续填 |
| 产物在线微调与下载预检 | 已完成 | 产物预览 → 双击网格 / 下载 | 在线修改发布新版本，下载前保存草稿并扫描残留占位符 |
| 信息提取入库与台账导出 | 已完成 | 工作台提取 → 提取台账导出 | 数值/币种/单位核验入账，导出规范 `.xlsx` 保留前导零 |
| 指令化排版与无模板制表 | 已完成 | 工作台 → 排版/制表引导卡 | Word 东亚字体/字号/行距/缩进排版，`generate_table` 自动制表 |
| 全局检索与任务崩溃恢复 | 已完成 | Spotlight 搜索 / 重试恢复 | 工作区聚合搜索；`recovery_failed` 支持不重跑模型显式收尾 |
| 500KB+ 大文档压测与打包 | 部分完成 | `scripts/verify_acceptance.py` | 验收脚本已就绪，正在针对超大文档做耗时与跨机打包调优 |

#### 右栏 · 卡片 1：演示环境与测试账号
- **启动方式**：本地个人工作台，无需注册/登录测试账号（访问 `http://127.0.0.1:8000`）。
- **模型配置**：左侧 **设置 → 模型接口** 填入 OpenAI 兼容 API Key（默认 DeepSeek `deepseek-chat`）。
- **演示数据**：点击 **载入校园演示资料** 一键导入 `大创项目立项与阶段进展报告.docx`、`软件工程课程成绩与实践学时表.xlsx`、`学科竞赛获奖与成果清单.md`、`团队通讯录与申报说明.txt` 及两份结题/报名模板。

#### 右栏 · 卡片 2：现场演示 2 条核心业务闭环
- **演示闭环 1（多源填表 → 溯源核对 → 在线修订 → 下载预检）**
  选用《学科竞赛团队报名与学分认定表.xlsx》发起自动填表 → 展开“处理过程与依据”看工具轨迹 → 点击单元格引用回跳原文高亮 → 双击待补格（如指导教师工号）在线修订并保存新版本 → 触发下载预检并验证 `=AVERAGE(E6:E7)` 公式完好保留。
- **演示闭环 2（提取入库导出 + 指令化 Word 排版）**
  对校园资料发起异步智能分类与关键信息提取，展示台账页面并导出 `.xlsx`；随后对《大创项目立项与阶段进展报告.docx》下达中文排版指令（宋体小四、1.5 倍行距、首行缩进 2 字符）并展示前后对比。

---

## P13 · 测试与初步运行情况（对应要求 7）

### 版面布局
- **顶部（18%）**：4 个横向大数字 KPI 卡片（`329 项` pytest 自动化用例、`41 个` 接口分层验证、`4 项` 前端工程检查、`5 大场景` 真模型验收脚本）。
- **左下（52%）**：自动化测试套件分布表（按 7 个测试目录列出用例数与核心覆盖点）。
- **右下（48%）**：3 条“典型问题与修复记录”卡片（问题现象 → 根因与修复方案）。

### 直接使用的文案
- **页标题**：测试与初步运行情况
- **副标题**：建立“单元 + 集成 + 架构红线 + 前端构建 + 真模型验收”五级验证体系

#### 顶部 4 项关键指标
- **329 项**：后端 pytest 自动化用例（7 个测试域）
- **41 项**：REST & SSE 接口全量路由与异常分支覆盖
- **4 项**：前端 `tsc` / `vite build` / `check-design` / `test-workflow` 校验
- **5 大场景**：`verify_acceptance.py` 真模型端到端准确率与耗时验收

#### 左下 · 测试计划与套件覆盖表
| 测试域 | 用例数 | 典型测试用例与验证重点 |
| --- | --- | --- |
| `tests/documents/` | 116 | 五格式解析、表头/合并区/公式保护、多槽位重复横线、Excel 原值/显示值分离 |
| `tests/agent/` | 115 | 主/子 Agent 调度、逐字引用与数值/币种/单位核验、防 Prompt 注入、防自引用 |
| `tests/storage/` | 34 | WAL 持久化、幂等上传与孤儿文件回收、部分产物续填、工作区全局搜索隔离 |
| `tests/api/` | 28 | 41 端点联调、Host/CSRF 拦截（403）、并发忙碌（409）、密钥不回显与校验脱敏 |
| `tests/runtime/` | 19 | 进程目录独占锁、线程池取消、SQLite 忙锁重试与 `recovery_failed` 显式恢复 |
| `tests/acceptance/` | 14 | 脚本模型驱动多轮续填、网格修订、下载预检、移动端 390px 无横向溢出走查 |
| `test_architecture.py` | 3 | AST 校验五层单向依赖、门面零 SQL、核心仓储强制 `workspace` 参数 |

#### 右下 · 主要问题与修复情况
- **问题 1：Word 同段/同格多条重复横线续填错位**
  *修复*：引入不可变 `slot_index` 槽位绑定（`slots.py`），始终映射原待填表的真实空位，多轮续填与人工修订不重新编号。
- **问题 2：Excel 格式化数值（百分比/前导零）抄录与计算冲突**
  *修复*：实现 `xlsx_display.py`，抄录保留显示文本（如 `002041`、`95%`），算术推导显式要求 `value_mode="raw"`（如 `0.95`）。
- **问题 3：任务收尾遇 SQLite 忙锁导致模型结果丢失**
  *修复*：新增 `pending_task_completions` 持久化收尾意图与有界重试，失败转入 `recovery_failed`，点击“重试恢复”直接落盘，不重跑模型。

---

## P14 · 项目组织与进度：分工、甘特图与计划对比（对应要求 8）

### 版面布局
- **上半区（32%）**：左右两张成员分工卡片（高焱 / 蒋徐杰），边界清晰。
- **下半区（68%）**：W1–W8 更新后甘特图（用不同色块区分：高焱主导、蒋徐杰主导、共同完成、下一阶段 W7–W8 冲刺），底部一条横幅写“当前进度与第一次计划对比”。

### 直接使用的文案
- **页标题**：项目组织与进度：团队分工与更新后甘特图
- **副标题**：前后端职责清晰解耦，核心功能与架构重构已于第 6 周提前达成

#### 上半区 · 成员分工
- **高焱 · 需求分析、前端工作台与验收测试**
  负责校园申报场景需求细化；React 19 工作台 6 大领域模块（对话、资料库、预览网格编辑、下载预检、常用信息、设置）与 visionOS 分层玻璃界面开发；校园演示样本构建、多端界面走查与汇报文档整理。
- **蒋徐杰 · 后端分层架构、Agent 编排与文档引擎**
  负责 FastAPI 五层架构重构与 41 个接口实现；SQLite 16 表与 FTS5 索引设计；Deep Agents 主/子 Agent 编排、8 项核验工具、五格式文档引擎、崩溃恢复机制及 329 项自动化测试。

#### 下半区 · 更新后甘特图（当前位于 W6 末，向 W7–W8 推进）
| 阶段任务 | 负责人 | W1 | W2 | W3 | W4 | W5 | W6 | W7 | W8 | 当前状态 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 需求调研与工作台原型设计 | 高焱 | ■ | ■ | | | | | | | 已完成（按期） |
| 五格式解析与 SQLite+FTS5 存储 | 蒋徐杰 | | ■ | ■ | ■ | | | | | 已完成（扩至 5 格式/16 表） |
| 五层架构重构与 8 项核验工具 | 蒋徐杰 | | | ■ | ■ | ■ | | | | 已完成（提前落地） |
| 网格微调、下载预检与前端联调 | 共同 | | | | ■ | ■ | ■ | | | 已完成（提前落地） |
| 329 项自动化测试与中期汇报 | 共同 | | | | | ■ | ■ | | | 已完成（超额覆盖） |
| 500KB 大文档压测与真模型调优 | 共同 | | | | | | | □ | □ | 下一阶段（W7–W8） |
| 跨机一键部署打包与终期答辩 | 共同 | | | | | | | □ | □ | 下一阶段（W7–W8） |

- **进度对比横幅**：第一次计划预计第 6 周完成基础填表与联调；实际已在第 6 周提前完成五格式解析（含 PDF）、在线网格微调、下载预检、崩溃恢复与 329 项测试，进度超前于原计划，W7–W8 集中攻坚大文档性能压测与交付文档。

---

## P15 · 风险应对与第三次答辩前冲刺计划（对应要求 8）

### 版面布局
- 左右分栏（左 45%，右 55%）。
- **左栏**：3 张风险与应对卡片（每张用“风险点 + 应对措施”两行结构，直白务实）。
- **右栏**：4 行任务清单表（功能、测试、部署、文档四个维度），明确第三次最终答辩前的交付物与验收标准。

### 直接使用的文案
- **页标题**：风险应对与第三次答辩前冲刺计划
- **副标题**：锁定大文档性能、边界模板与答辩环境稳定性，明确 W7–W8 终期交付清单

#### 左栏 · 当前主要风险与应对措施
- **风险 1 · 500KB+ 大文档解析与 ≤90s 响应时延压力**
  *应对*：依托 FTS5 预召回、Excel 源坐标直读与 `base_artifact_id` 分批续填压缩无效上下文，减少模型无效推理轮次。
- **风险 2 · 复杂异构合并表格与多级表头识别边界**
  *应对*：持续强化 `read_document(include_structure=true)` 结构摘要与写回前校验，无法确信的位置统一降级列入待补清单并交给前端网格人工确认，绝不强行覆盖。
- **风险 3 · 答辩现场第三方模型 API 限流或网络抖动**
  *应对*：设置页支持秒级切换备用 OpenAI 兼容服务商，同时保留历史产物与 `recovery_failed` 断点恢复能力，并准备离线脚本模型兜底演练环境。

#### 右栏 · 第三次最终答辩前任务计划（W7–W8）
| 维度 | 具体任务与终期验收标准 | 负责人 |
| --- | --- | --- |
| **功能收尾** | 优化超大 Excel/Word 分页读取与分批续填耗时；完善多版本产物对比体验与导出文件命名规范。 | 蒋徐杰 / 高焱 |
| **测试验收** | 构造完整赛题规模样本集（含 ≥500KB 文档与多份异构模板），运行 `verify_acceptance.py` 固化平均准确率（`≥80%`）与平均响应时间（`≤90s`）评测报告。 | 共同 |
| **部署打包** | 整理跨平台一键启动脚本，锁定 `uv.lock` 与前端 `dist` 构建产物，在干净机器验证 1 分钟内完整拉起服务。 | 蒋徐杰 |
| **文档交付** | 完成最终课程设计报告、数据库与 41 项 REST API 技术说明书、用户操作手册、答辩演示视频与终期 PPT。 | 高焱 / 共同 |
