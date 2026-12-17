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
   - 提取结果经过类型、逐字引用与数值核验，随任务成功一起入账。直接抄录保留完整数值边界；算术推导保存输入、单位、操作和来源。导出的 Excel 台账保留数值、布尔值及文本编号的前导零。
   - 数值字段引用须无歧义，多列通过 `cell_sources` 分别绑定来源。推导加减要求同单位，乘除核对单位代数，单位声明还需与原文或 `unit_sources` 引用一致。未实现自动单位换算，不能核验时列入待补项。
   - 金额符号、前后置币种与数值作为同一段证据核验；不能把负退款抄成正数，也不能用别处的币种覆盖该金额自身的币种。
   - Excel 来源同时保留原始值与显示文本。编号 `002041`、百分比 `95%` 按显示文本引用和抄录；对格式化数值进行计算时显式使用 `value_mode="raw"`，例如原始值 `0.95`。无法可靠解释的格式会显示原值与提示，不猜测。
   - 提取台账与导出均保存 `source_task_id`，区分执行轮次和指令来源；旧记录缺少来源轮次时明确显示未知。
   - PDF 资料可在原件和解析文本预览之间切换。可提取文本按页定位、检索和引用，纯扫描件可查看原件。
3. **表格自定义数据填写与汇总生成模块**
   - 支持 Word 表格/行内占位符与 Excel 单元格填写，支持 `{{字段}}`、`____` 占位符及多行动态续写，严格保护原有表头标签、合并区域与公式（如 `=SUM`、`=AVERAGE`）。
   - 支持在无预设模板时按用户要求直接从多源资料生成格式严谨、列宽自适应的 `.xlsx` 或 `.docx` 汇总表格（`generate_table`）。
   - 模型填写值通过 `document_id + address + quote` 校验原文依据并在写入后回读核对。缺失或冲突项列入待补项。
   - 在生成的 Word / Excel 表格中双击可编辑单元格，或从审阅卡片修改。待补项可直接填到对应单元格，没有明确位置的项可确认消减。保存会发布新版本，保留旧版供预览和下载。
   - 同格多个占位符可分别修订；有明确地址的待补项须通过最终文件回读后才能确认完成。
   - Word 同段或同格的重复横线可按“第 1 空／第 2 空”分别填写。接口 `slot_index` 从 0 起，始终对应原待填表格的空位，续填和人工修订不重新编号。
   - 同格部分字段已填时仍可单独补录其余占位符。待补项通过 `missing_items` 明确传入位置和占位符；首次绑定检查真实槽位。错误提供字段路径、错键、合法选项和实际标记，并以 error 工具消息返回。
   - 自动续填继承旧待补项绑定，删除旧事项必须通过最终文件回读。没有历史写入记录的多槽格也可逐项编辑。
   - 本轮可信来源支持值、实际写入旧绑定并回读一致后，待补自动进入“本轮已解决”；未绑定、仍有冲突或依据不足的项目保留。当前结果和历史说明分开，工具回执、报告和文件卡共用结案结果。
   - Excel 写回时保留原有公式与合并区域，并标记 `fullCalcOnLoad` / `forceFullCalc`，交由 Excel 打开后重算。
   - 有未保存修改时，下载按钮显示“保存并下载”，写入成功后才检查并下载对应新版本。下载前检查文件实际残留的明确占位符，可跳转补填或明确确认留空；普通空白格不一律阻拦。卡片、预览和侧栏共用同一草稿与下载流程。
   - 正在输入的最后一格也会在下载前提交；无效输入保留并阻止下载。“保留占位符下载”保留标记字面值，不会清空文件。

每轮的「活动」运行中显示当前动作，完成后默认收起；展开先看关键操作，查阅资料的细节再单独展开。拒写原因、重试与核验结果保留，重试成功的原步骤标为「已纠正」。摘要不重复完整填写值。模型服务明确提供公开摘要时单列并标明来源，否则仅展示真实执行轨迹。

输入框旁的思考等级用于接下来发送的消息，不改变全局设置；文件确认后，任务仍沿用提交时的档位。上传默认单文件上限 80 MiB（服务端可配置）；传完进入后台解析，浏览器分别显示传输进度与处理结果。格式自身的解析上限仍适用。

## 演示浏览器

前端构建兼容目标为 Chrome 80 及以上。不支持新版视口单位、Flex 间距、原生 `inert` 或完整光学效果时，工作台回退到基础布局、可用的弹层焦点管理与 CSS 材质。Chrome 110 以下对主工作台改用独立模糊背景图层保留磨砂，并禁用菜单等控件有合成兼容风险的背景采样滤镜和 WebGL 装饰；搜索弹层仍保留整页模糊。遇到显卡合成异常，也可在地址后加 `?glass=compat` 强制进入同一模式。在 `chrome://version` 可核对浏览器版本。

## 快速启动

需要 Python 3.12+ 与 Node.js 20+。

```bash
uv sync
npm ci --prefix frontend
npm --prefix frontend run build
uv run uvicorn folio.api:app --host 127.0.0.1 --port 8000
```

每个数据目录运行一个 API 进程。服务启动时独占该目录，线程池可以并行处理不同对话的任务。
任务进入 running 和构建模型前持久化检查点快照，进程异常退出时同时恢复台账和模型上下文。准备阶段和收尾阶段仅对临时 SQLite 忙锁有界重试；永久错误或持续写忙进入可见的 `recovery_failed` 状态，保留恢复记录并释放工作线程。点击“重试恢复”只提交原收尾意图，不重跑模型；提交或恢复阶段不接受取消。

上传在写入原文件前持久化导入意图，启动时取得独占锁后回收确定没有资料记录的受管文件，保留已归档资料和不属于应用管理的文件。

1. 打开 [Folio 工作台](http://127.0.0.1:8000)，点击左侧导航 **设置 → 模型接口**，填写服务商地址（默认 `https://api.deepseek.com`）、API Key，可点击“获取模型列表”选择 `deepseek-chat` 并保存。密钥仅保存在本机 `data/provider.json`。
2. 回到 **工作台**，点击 **载入校园演示资料**，一键导入四格式校园样本集（大创阶段报告 `.docx`、课程成绩与学时 `.xlsx`、竞赛获奖清单 `.md`、团队通讯录 `.txt`）及两份 Word/Excel 申报模板。
3. 可直接描述要处理的文件，也可从工作台或资料库指定模板；下方引导卡片可体验**生成多源汇总表**、**提取关键信息入库**与**指令化文档排版**。
4. 已有常用信息会自动用于任务。Agent 发现可复用的新信息时，会在回复里展示候选；点击「保存」才会入库。从搜索结果补全生成文件，会在上传补充资料前读取真实来源对话；无会话的 API 产物会创建独立派生对话，原任务保持不变。发送区显示所选底稿和补充资料，任务按文档 ID 绑定资料，不靠名称或序号区分。
5. Agent 第一次写入一份文件前，会在工作台列出需要授权的文件；本对话内已允许的文件不会再问。结果支持查看原件和生成版本。上传待填表格或从资料库点击“去填表”时，空草稿会自动带入填写指令，已有自定义要求保留。全局搜索支持所有可见资料和待填表格的文件名，包括没有可提取正文的扫描 PDF。
6. 连续上传 A、B 两份表格时，未修改的自动草稿跟随最后选择，手写要求不会覆盖。

### 命令行演示与验收脚本

```bash
# 导入校园样本集并执行一次多源填表，结果保存至 data/
uv run python scripts/demo.py

# 连接真实在线大模型执行三大模块 + 异步分类全流程验收（输出准确率与耗时）
uv run python scripts/verify_acceptance.py --url http://127.0.0.1:8000
```

验收脚本实际执行 Word/Excel 填表、提取、无模板制表和编辑，并检查下载回读、准确率及耗时。分类预期排除常用信息资料，与后端候选集合一致；提取按字段名、类型、值与引用核验，Word 按有效字体、字号、行距及缩进核验。数值、编号和电话保持严格匹配，模板组合字段允许有依据的完整表达。任一必测项失败返回非零；可用 `--min-accuracy`、`--max-seconds` 显式设置阈值。

## 核心 API 接口说明

完整交互文档可在服务启动后访问 [OpenAPI 调试页](http://127.0.0.1:8000/docs)。路径中的 `w` 为工作区 ID。

| 方法 | 路径 | 用途 |
| --- | --- | --- |
| GET | `/health` | 服务与模型配置状态 |
| GET / PUT | `/api/settings` | 读取 / 保存模型配置（密钥只写不回显） |
| POST | `/api/settings/models` | 获取 OpenAI 兼容接口可用模型列表 |
| GET / POST | `/api/workspaces` | 列出 / 创建独立个人空间 |
| GET | `/api/workspaces/{w}/search?q=...&limit=...` | 搜索可见资料/待填表格文件名、资料正文、常用信息、生成文件与对话；仅文件名命中时不伪造 address/offset |
| POST | `/api/workspaces/{w}/seed` | 幂等导入演示资料与待填表格；已删除的示例可重新恢复 |
| GET / POST | `/api/workspaces/{w}/classify` | GET 返回工作区最近的在途分类任务或 `null`。POST 复用同批资料在途任务；省略 `document_ids` 为全选，显式空数组返回 422 |
| GET | `/api/workspaces/{w}/classify/{id}` | 查询异步分类状态与结果，新任务的 `items[].recognition_source` 标明结构识别或语义识别 |
| GET / POST / DELETE | `/api/workspaces/{w}/documents[/{id}]` | 上传、查看、下载或移除资料与待填表格；上传携带稳定 `operation_id`，重试复用同一结果；分类在途资料暂不可删除（409） |
| GET / DELETE | `/api/workspaces/{w}/extractions[/{id}]` | 查询或删除 SQLite 结构化提取入库记录 |
| GET | `/api/workspaces/{w}/extractions/export` | 将已入库的提取数据导出为格式规范的 `.xlsx` 台账 |
| GET / PUT / DELETE | `/api/workspaces/{w}/memories[/{id}]` | 管理跨对话生效的个人常用信息与填表偏好 |
| GET / POST / DELETE | `/api/workspaces/{w}/conversations[/{id}]` | 详情默认返回最近 30 轮。用 `limit`（1–100）设置页大小，将上页的 `next_before` 传给 `before` 可读取更早轮次。每页含生成文件摘要，完整依据可在文件预览中查看 |
| GET / POST | `/api/workspaces/{w}/tasks` | GET 读取在途任务；POST 支持 `operation_id` 幂等重试、`base_artifact_id` 底稿及 `supplementary_document_ids` 补充资料 |
| POST | `/api/workspaces/{w}/tasks/{id}/file-confirmation` | 提交 `file_confirmation.id` 与 `approved`，继续暂停的任务；允许范围限定为清单内文件及当前对话 |
| POST | `/api/workspaces/{w}/tasks/{id}/memory-confirmation` | 提交 `memory_suggestions[].id` 与 `approved`，保存或忽略该候选 |
| POST | `/api/workspaces/{w}/tasks/{id}/cancel` | 停止排队或运行中的任务，返回任务当前状态 |
| POST | `/api/workspaces/{w}/tasks/{id}/recover` | 重试 `recovery_failed` 任务的持久收尾操作（返回 202）；不重新执行模型 |
| GET | `/api/workspaces/{w}/tasks/{id}` | 查询任务状态、从提交到结束的耗时（`duration_ms`，包括等待文件确认）、回复与生成文件 |
| GET | `/api/workspaces/{w}/tasks/{id}/events?after=0` | 按序号增量获取主/子 Agent 工具调用轨迹 |
| GET | `/api/workspaces/{w}/artifacts/{id}[/download]` | 预览生成文件、二维表格网格与原文依据报告 / 下载生成文件 |
| GET | `/api/workspaces/{w}/artifacts/{id}/download-check` | 按实际文件检查明确占位符，返回绑定该版本的下载目标、全部数量及最多 200 条位置详情；不把普通空白认作必填项 |
| POST | `/api/workspaces/{w}/artifacts/{id}/conversation` | 校验并获取续填对话；无会话产物原子复用或创建带 `origin_task_id` 的派生会话 |
| POST | `/api/workspaces/{w}/artifacts/{id}/edit` | 提交 `edits`（`address`、`value`，多槽时传 `placeholder` 或原始 `slot_index`）及可选 `resolved_missing`，保存新版本（返回 201） |

删除对话会清理该对话的生成文件、各次修订、任务记录和模型检查点。已入账的提取记录、原始资料与常用信息归属工作区，可分别管理。
失败任务已生成的可用文件会标注为部分生成文件，并允许安全续填；尚待恢复的任务产物暂不进入正式文件入口。重复发送相同 `operation_id` 返回原任务，用户明确发起另一操作时即使文字相同也可以执行。

网页所有生成文件下载入口先保存共享草稿，再执行下载检查；原有二进制下载接口保持兼容。没有发现明确占位符不等同于所有业务字段都已填写，用户仍需核对普通空白和业务内容。

## 代码结构

```text
src/folio/
  agent.py         Deep Agents 编排配置、子 Agent 边界与通用模型装配
  openai_chat.py   标准 OpenAI 兼容协议聊天模型适配器
  tools/           八个自定义工具、混合检索、逐字引用与数值核验、跨轮指令来源及入库落盘
    values.py      抄录数值的完整原文边界与显式算术推导核验
    quantities.py  数值、正负号与前后置币种的统一证据区间
    units.py       通用单位代数与原文单位证据核验，不推断业务口径或换算系数
    evidence.py    单次工具调用共用的来源上下文、逐字引用及工作区校验
    events.py / trace.py 真实工具状态、结构化错误、轻量回执与证据位置
  services/artifacts.py 生成文件预览、人工修订发布、版本历史与原文依据报告
  services/delivery.py 下载预检、旧产物交付摘要补齐与工作区校验
  services/classification.py 按工作区和资料集合复用在途作业、异步分类与结构回退
  services/runtime.py 数据目录进程锁、工作队列与取消
  services/task_completion.py 持久收尾意图、有界忙锁重试、故障状态及显式恢复
  services/trace.py 轨迹引用可用性、工作区隔离及显式公开模型摘要
  services/search.py 工作区聚合搜索与原文摘录
  documents/       五种格式的结构化解析、表格网格、类型识别、模板写回、汇总制表与中文排版
    missing.py     结构化 `missing_items` 槽位绑定、校验与待补项对账
    missing_evidence.py 最终文件回读核验、当轮依据证明与结案历史
    validation.py  结构化参数错误
    delivery.py    实际文件占位符扫描及可证明的原始空位定位
    xlsx_display.py 原始值与显示文本、保守格式解析及可见降级
  campus_seed.py   纯校园场景（大创/竞赛/成绩/通讯录）四格式样本与双模板生成
  store.py         工作区存储门面
  storage/         SQLite 持久化、台账提交、分页历史，以及生成文件、未提交上传和模型检查点的回收
    checkpoints.py 任务前持久化快照、成功提交与异常恢复
  api.py           FastAPI 异步服务、智能分类接口、台账导出与静态前端托管
  config.py        环境变量与默认配置
frontend/          React 19 + TypeScript + Vite visionOS 分层玻璃工作台
  src/workspace/   工作区导航和 Spotlight 全局搜索
  src/library/     幂等上传和重试、恢复分类进度、列表过滤与文件操作
  src/conversation/ 工作区在途任务流、终态资源刷新、带底稿与保存授权的任务提交
  src/preview/     生成文件网格预览（含 artifact-grid.css）、逐格原文核对、在线微调与版本切换
    ArtifactDownloads.tsx 共享草稿保存、下载预检与明确留空确认
    ArtifactCellReview.tsx 单元格字段、来源与即时编辑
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
node --test frontend/scripts/test-workflow.mjs
```
