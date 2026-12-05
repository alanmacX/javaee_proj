# Folio · 基于大语言模型的文档理解与多源数据融合系统

面向校园申报与多源材料复用场景的个人文档工作台（金陵科技学院软件工程综合课设）。基于 **Deep Agents** 编排架构构建，支持上传 `DOCX / XLSX / MD / TXT / PDF` 多源非结构化与半结构化资料，通过自然语言完成**文档智能编辑排版**、**非结构化关键信息提取入库**以及**Word/Excel 模板填写与自定义汇总制表**。

## 三大核心模块与已实现能力

1. **文档智能操作交互模块**
   - 自然语言驱动 `.docx / .md / .txt` 文字编辑，可在上一轮生成文件上继续修改。Word 支持按地址替换，全文替换覆盖正文、页眉、页脚和嵌套表格。
   - 支持 Word 中文字体（含 `w:eastAsia` 东亚字体映射，如黑体/宋体）、字号（二号至五号/磅值）、加粗/斜体/下划线、左/中/右/两端对齐、多倍行距与首行缩进排版。
   - 工作台首页内置三大核心能力快捷引导与一键校园演示样本导入，生成文件保留完整操作记录与前后对比预览。
2. **非结构化文档信息提取与分类入库模块**
   - 导入文档时自动识别文档类别（项目课题记录、竞赛成果、课程成绩、申报登记模板等）及包含的数据类型（表格结构、日期时间、数值指标、编号标识、联系方式）。
   - 提供异步智能分类识别接口 `POST /api/workspaces/{w}/classify`，支持结合大模型细化文档类别与结构摘要。
   - 提取结果经过类型和逐字引用校验，随任务成功一起入账，支持按字段检索和回跳原文。导出的 Excel 台账保留数值、布尔值及文本编号的前导零。
   - PDF 资料可在原件和解析文本预览之间切换。可提取文本按页定位、检索和引用，纯扫描件可查看原件。
3. **表格自定义数据填写与汇总生成模块**
   - 支持 Word 表格/行内占位符与 Excel 单元格填写，支持 `{{字段}}`、`____` 占位符及多行动态续写，严格保护原有表头标签、合并区域与公式（如 `=SUM`、`=AVERAGE`）。
   - 支持在无预设模板时按用户要求直接从多源资料生成格式严谨、列宽自适应的 `.xlsx` 或 `.docx` 汇总表格（`generate_table`）。
   - 模型填写值通过 `document_id + address + quote` 校验原文依据并在写入后回读核对。缺失或冲突项列入待补项。
   - 在生成的 Word / Excel 表格中双击可编辑单元格，或从审阅卡片修改。待补项可直接填到对应单元格，没有明确位置的项可确认消减。保存会发布新版本，保留旧版供预览和下载。

## 快速启动

需要 Python 3.12+ 与 Node.js 20+。

```bash
uv sync
npm ci --prefix frontend
npm --prefix frontend run build
uv run uvicorn folio.api:app --host 127.0.0.1 --port 8000
```

每个数据目录运行一个 API 进程。服务启动时独占该目录，线程池可以并行处理不同对话的任务。

1. 打开 [Folio 工作台](http://127.0.0.1:8000)，点击左侧导航 **设置 → 模型接口**，填写服务商地址（默认 `https://api.deepseek.com`）、API Key，可点击“获取模型列表”选择 `deepseek-chat` 并保存。密钥仅保存在本机 `data/provider.json`。
2. 回到 **工作台**，点击 **载入校园演示资料**，一键导入四格式校园样本集（大创阶段报告 `.docx`、课程成绩与学时 `.xlsx`、竞赛获奖清单 `.md`、团队通讯录 `.txt`）及两份 Word/Excel 申报模板。
3. 可直接选用模板填表，或点击下方三张引导卡片体验**生成多源汇总表**、**提取关键信息入库**与**指令化文档排版**。

### 命令行演示与验收脚本

```bash
# 导入校园样本集并执行一次多源填表，结果保存至 data/
.venv/bin/python scripts/demo.py

# 连接真实在线大模型执行三大模块 + 异步分类全流程验收（输出准确率与耗时）
.venv/bin/python scripts/verify_acceptance.py --url http://127.0.0.1:8000
```

## 核心 API 接口说明

完整交互文档可在服务启动后访问 [OpenAPI 调试页](http://127.0.0.1:8000/docs)。路径中的 `w` 为工作区 ID。

| 方法 | 路径 | 用途 |
| --- | --- | --- |
| GET | `/health` | 服务与模型配置状态 |
| GET / PUT | `/api/settings` | 读取 / 保存模型配置（密钥只写不回显） |
| POST | `/api/settings/models` | 获取 OpenAI 兼容接口可用模型列表 |
| GET / POST | `/api/workspaces` | 列出 / 创建独立个人空间 |
| GET | `/api/workspaces/{w}/search?q=...&limit=...` | 搜索当前工作区的资料原文、常用信息、生成文件与对话 |
| POST | `/api/workspaces/{w}/seed` | 一键导入纯校园场景四格式演示资料与模板 |
| GET / POST | `/api/workspaces/{w}/classify` | GET 返回工作区最近的在途分类任务或 `null`。POST 提交分类，选中同一批资料时复用在途任务并返回 202 |
| GET | `/api/workspaces/{w}/classify/{id}` | 查询异步分类状态与结果，新任务的 `items[].recognition_source` 标明结构识别或语义识别 |
| GET / POST / DELETE | `/api/workspaces/{w}/documents[/{id}]` | 上传、查看、下载或移除源文档与表格模板 |
| GET / DELETE | `/api/workspaces/{w}/extractions[/{id}]` | 查询或删除 SQLite 结构化提取入库记录 |
| GET | `/api/workspaces/{w}/extractions/export` | 将已入库的提取数据导出为格式规范的 `.xlsx` 台账 |
| GET / PUT / DELETE | `/api/workspaces/{w}/memories[/{id}]` | 管理跨对话生效的个人常用信息与填表偏好 |
| GET / POST / DELETE | `/api/workspaces/{w}/conversations[/{id}]` | 详情默认返回最近 30 轮。用 `limit`（1–100）设置页大小，将上页的 `next_before` 传给 `before` 可读取更早轮次。每页含生成文件摘要，完整依据可在文件预览中查看 |
| POST | `/api/workspaces/{w}/tasks` | 异步提交填表、制表、提取或文档编辑任务（返回 202） |
| POST | `/api/workspaces/{w}/tasks/{id}/cancel` | 停止排队或运行中的任务，返回任务当前状态 |
| GET | `/api/workspaces/{w}/tasks/{id}` | 查询任务状态、耗时（`duration_ms`）、回复与生成文件 |
| GET | `/api/workspaces/{w}/tasks/{id}/events?after=0` | 按序号增量获取主/子 Agent 工具调用轨迹 |
| GET | `/api/workspaces/{w}/artifacts/{id}[/download]` | 预览生成文件、二维表格网格与原文依据报告 / 下载生成文件 |
| POST | `/api/workspaces/{w}/artifacts/{id}/edit` | 提交 `edits`（`address` 和 `value`）及可选的 `resolved_missing`，直接保存生成文件的新版本（返回 201） |

删除对话会清理该对话的生成文件、各次修订、任务记录和模型检查点。已入账的提取记录、原始资料与常用信息归属工作区，可分别管理。

## 代码结构

```text
src/folio/
  agent.py         Deep Agents 编排配置、子 Agent 边界与高效执行提示词
  tools/           八个自定义工具、混合检索、逐字引用校验与入库落盘
  services/artifacts.py 生成文件预览、人工修订发布、版本历史与原文依据报告
  services/classification.py 按工作区和资料集合复用在途作业、异步分类与结构回退
  services/runtime.py 数据目录进程锁、工作队列与取消
  services/search.py 工作区聚合搜索与原文摘录
  documents/       五种格式的结构化解析、表格网格、类型识别、模板写回、汇总制表与中文排版
  campus_seed.py   纯校园场景（大创/竞赛/成绩/通讯录）四格式样本与双模板生成
  store.py         工作区存储门面
  storage/         SQLite 持久化、台账提交、分页历史，以及生成文件和模型检查点的回收
  api.py           FastAPI 异步服务、智能分类接口、台账导出与静态前端托管
  config.py        环境变量与默认配置
frontend/          React 19 + TypeScript + Vite visionOS 分层玻璃工作台
  src/workspace/   工作区导航和 Spotlight 全局搜索
  src/library/     逐文件上传和重试、恢复分类进度、列表过滤与文件操作
  src/preview/     生成文件网格预览（含 artifact-grid.css）、逐格原文核对、在线微调与版本切换
  src/settings/    外观、模型与高级运行参数（含 advanced-runtime.css）
scripts/           命令行演示脚本与全流程准确率/响应时间验收脚本
tests/             Deep Agents 调度闭环、文档读写与界面隔离验收测试
```

## 自动化验证

```powershell
uv run pytest -q
uv run ruff check src tests scripts
npm --prefix frontend exec tsc -- --noEmit -p frontend/tsconfig.json
npm --prefix frontend run build
node frontend/scripts/check-design.mjs
```
