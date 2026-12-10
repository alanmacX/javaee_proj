# Folio 仓库协作约束

Folio 定位为**个人文档与多源信息处理助手**（后续可平滑演进为开放 Demo）。本文件只约束核心架构原则与工程红线，不记录单次修复细节。冲突优先级：用户当次明确指令 > 子目录 AGENTS.md > 本文件 > README / 设计文档。

## 1. 设计哲学与边界

- **硬保护 + 软可见**：对不可逆风险严格拦截（保护原件、表头、公式、已有内容、工作区隔离与密钥隐私）；对难以形式化证明的业务表达与轻度格式差异，优先呈现依据与提示给用户人工核对，避免把个人助手做成动辄拒写的重型证明机。
- **开发期保持轻盈**：开发阶段优先收敛单一最新协议（如统一使用 `missing_items`），不为历史开发期格式保留多层兼容补丁；做减法优先于叠补丁。
- **聚焦核心格式**：表单填写与在线修订以 `.docx` / `.xlsx` 为核心；`.md` / `.txt` 侧重资料来源与纯文本编辑；`.pdf` 为只读来源（可提取文本按页引用，纯扫描件仅提供原件查看）。

## 2. 环境与命令

- 需要 Python 3.12+（`uv` 管理）与 Node.js 20+（`frontend/` 下 `npm`）。不硬编码 `.venv/bin/...` 或个人机器路径，文本与子进程统一 UTF-8。

```powershell
uv sync
npm ci --prefix frontend
uv run uvicorn folio.api:app --host 127.0.0.1 --port 8000   # 启动（需先 build 前端）
uv run pytest -q                                            # 全量后端测试（可按 tests/<domain>/ 分域运行）
uv run ruff check src tests scripts                         # 后端 lint
npm --prefix frontend run build                             # 前端构建（含 check:design 与 tsc）
node --test frontend/scripts/test-workflow.mjs              # 前端工作流测试
```

## 3. 架构与红线

- **单向分层**：`api.py`（装配与边界防护）→ `routers/`（HTTP 合同）→ `services/`（业务与后台任务）→ `storage/`（SQLite 持久化）→ `tools/` 与 `documents/`（通用工具与纯文档引擎）。
  - `documents/` 不得导入上层；`storage/` 不得导入 `services/`、`routers/`、`tools/`；`tools/` 不得导入 `services/`、`routers/`；`routers/` 不得直连 `storage/`、`tools/`；`store.py` 保持纯门面。以上由 `tests/test_architecture.py` 强制校验。
- **租户隔离（红线）**：所有接口与 `storage/` 按 ID 查询/写入必须以 `workspace` 为必填参数并校验归属；仅显式 `NotFoundError` 映射为 404。
- **密钥与隐私（红线）**：API Key 仅保存在本机 `data/provider.json`，不得写入 SQLite、日志、事件轨迹、报错透传或前端响应（只写不回显）；用户资料正文不得写入日志；`data/` 不得提交仓库。
- **模型通用化**：统一走标准 OpenAI 协议（`openai_chat.py`），不做特定厂商域名特判；运行时配置读写加锁，后台任务持不可变快照；`/api/settings/models` 校验同源（含每一跳重定向）、禁用隐式代理并限制响应体大小。
- **本地边界与并发**：默认启用 `Host` 白名单（可通过 `FOLIO_ALLOWED_HOSTS` 扩展）与写请求同源 `Origin`/`Sec-Fetch-Site` 防护；每数据目录单进程独占锁；等待存储时不得持有取消锁。
- **体量控制**：单业务文件超过 **600 行**时应按职责拆分，400–600 行作为提示线。

## 4. Agent、工具与文档写回

- **精简正交工具**：当前基线 **8 个**（上限 10 个），严禁新增按特定来源/目标组合分支的特化工具；禁用 Deep Agents 内置虚拟文件系统工具与写权限默认子 Agent。
- **禁止过拟合（红线）**：业务语义判断（分类、字段映射、口径对齐、冲突解释）交给 LLM，严禁编写中文业务关键词词表或依赖演示数据（`campus_seed.py`）；代码只负责通用格式解析（日期、数值、地址、占位符集中于 `documents/slots.py`）、参数校验、引用核验与无损写回。
- **记忆与降级**：已有常用信息在任务首轮自动注入上下文；工作台通过 `remember_user_fact` 提议保存具体候选，用户确认后才入库。API 直接写入仍严格要求本轮显式 `allow_memory` 授权。LLM 降级（如分类回退结构识别）须标明来源并记录 warning（不含资料正文与密钥）。
- **无损写回与依据**：写回始终基于副本，保护原件、表头、公式、合并区域与有效符号（`-`/`——`/`无`/`/` 不可当空位覆盖）；模型写入须提供 `document_id + address + quote` 来源依据，不确定项留空列入 `missing_items`；人工修订可无原文引用，但仍须执行位置保护与写后回读。
- **数值精度**：推导核验支持通用单位代数（不做隐式单位换算）及 `1e-8` 数值精度容差；无法自动核验时列入待补项。

## 5. 前端与界面

- 按 `workspace/`、`conversation/`、`library/`、`memories/`、`preview/`、`settings/` 业务域拆分；界面文案统一使用「工作台、资料库、常用信息、待填表格、生成文件、待补项」。
- 视觉延续 **visionOS 分层玻璃**（`tokens.css` + `frontend/scripts/check-design.mjs`），不做指针跟随光效、视差或常驻帧循环；WebGL 光学层失败或降低透明度时回退 CSS 材质；390px 无横向溢出；每页唯一 `h1`。
- **异步与连接**：切换工作区、组件卸载或任务终态后必须中止请求并关闭 SSE，禁止空闲轮询；SSE 断线重连须有上限。

## 6. 验证与交付

- 按改动范围验证：后端改动跑 `uv run pytest -q`（或对应域目录）与 `uv run ruff check src tests scripts`；前端改动跑 `npm --prefix frontend run build`、`tsc --noEmit` 与 `node --test frontend/scripts/test-workflow.mjs`。
- 未经用户同意，不得随意新增/升级依赖或改写提交历史。
