# 项目模块关联图

更新日期：2026-12-03。面向开发者：说明模块职责、调用关系、数据流和存储，修改代码前先确认影响范围。怎么用见 [user-guide.md](user-guide.md)，为什么这样设计见 [design.md](design.md)。

## 1. 整体结构

Flask 单进程应用，前端为 `templates/index.html` 加原生 JavaScript 模块（无框架、无构建），通过 HTTP API 访问后端；页面用 URL hash 切换。

```mermaid
flowchart TD
    UI["前端：templates/index.html + static/*.js"] --> APP["app.py：入口与模块注册"]
    APP --> CT["课程与学生<br/>course/"]
    APP --> UP["资料与图片<br/>retrieval/：uploads、assets、vision"]
    APP --> RT["检索<br/>retrieval/engine、llm/embed"]
    APP --> GEN["讲义生成<br/>lecture/"]
    APP --> OUT["审核与派生<br/>lecture/、slides/、render/"]
    APP --> EXT["出题 / 阅卷 / 对照实验<br/>quiz/、lecture/evaluation"]
    RT --> AG["Agent<br/>agents/：学情检索、出题核对、阅卷"]
    EXT --> AG
    GEN --> LLM["llm/：模型调用"]
    OUT --> LLM
    EXT --> LLM
    AG --> LLM
    AG --> VLM
    UP --> VLM["retrieval/vision.py：视觉模型"]
    CT --> PG[("PostgreSQL")]
    RT --> PG
    GEN --> PG
    OUT --> PG
    EXT --> PG
    UP --> USQ[("uploads.sqlite3")]
    EXT --> GSQ[("grading.sqlite3")]
```

| 入口 | 说明 |
| --- | --- |
| `tools/dev.sh` | 检查依赖与 `.env`，运行 `server/init_db.py`，再启动 `server/app.py`（默认 127.0.0.1:5055） |
| `server/app.py` | 讲义上下文与生成、任务接口、生成记录与讲义查看；创建共享任务队列与生成锁，注册其余模块的路由（导出在 `render/exports.py`，学生档案在 `course/profiles.py`，引导与课程班级选择在 `workspace.py`，检索索引在 `retrieval/api.py`）；所有请求先检查 Host 是本机名字（防 DNS 重绑定），写请求再检查 Origin 与大小 |
| `server/schema.sql`、`server/init_db.py` | 表结构与增量初始化；开发环境的演示数据在 `server/seed/`（安装包不带） |
| `server/tests/` | 单元与集成测试，不进安装包 |
| `.github/workflows/tests.yml` | 推送到 `main` 和涉及服务代码的 Pull Request：先 `ruff check server tools`（规则在 `ruff.toml`，只查语法错误、未使用的导入和未定义的名字；版本固定在 `requirements-dev.txt`），再在 PostgreSQL 服务容器里运行 `server/init_db.py` 和 `server/tests` |

## 2. 页面与前端模块

| 页面（路由） | 前端脚本 | 主要接口 |
| --- | --- | --- |
| 首页 `#home`（默认页，显示下一步、备课流程和最近的讲义） | `guide.js`（也负责顶部的「下一步」） | `/api/health`、`/api/courses`、`/api/courses/<id>/knowledge`、`/api/lectures`、`/api/lectures/<id>/presentations`、`/api/quizzes`、`/api/grading` |
| 备课 `#workbench`（打开的讲义；没有讲义时是左栏所选备课的编辑区）、`#lesson/new`（新建备课）、`#lesson/<key>`（编辑这节课；`#page-workbench[data-view="lesson"]` 显示编辑区，`"lecture"` 显示讲义） | `app.js`、`workbench.js`、`lecture-list.js`、`course-manager.js`、`handoff.js`、`jobs.js`、`live.js`、`batch.js`、`teaching.js`、`lecture-workflow.js`、`lesson-settings.js`、`retrieval.js`（课程资料依据，含学情补充）、`quick-start.js`、`vision.js`、`agent-trace.js` | `/api/bootstrap`、`/api/context`、`/api/lectures`、`/api/jobs`（带 `learner_agent_id`）、`/api/jobs/batch`、`/api/job-status`、`/api/jobs/<id>/stream`、`/api/figures/render`、`/api/course-tasks*`、`/api/retrieval/learner-agent*` |
| 出题 `#quizzes` | `quizzes.js`、`agent-trace.js` | `/api/quizzes`（`lecture_id` 为配套出题；结果里每题的 `verification` 和整组的 `agent_trace`） |
| 阅卷 `#grading` | `grading.js`、`grading-evidence.js`、`agent-trace.js` | `/api/grading`（上传可带 `student_id`）、`/api/grading/<id>/evidence-drafts` |
| 课程 `#materials/resources`（课程资料，`#materials` 也到这里）、`#materials/knowledge`（知识点库）、`#materials/classes`（班级）、`#courses`（全部课程）；旧链接 `#materials/new`、`#materials/<key>` 改到 `#lesson/…` | `course-page.js`、`knowledge.js`、`uploads.js`、`vision.js` | `/api/courses*`（含 `/api/courses/<id>/knowledge`）、`/api/knowledge/*`、`/api/course-tasks*`、`/api/uploads*`、`/api/vision/*` |
| 班级 `#profiles`（班级画像）、`#profiles/students`（学生）、`#profiles/resources`（班级资料）、`#profiles/new`、`#profiles/import`、`#profiles/<id>` | `class-page.js`、`student-roster.js`、`profiles.js`、`roster-import.js`、`uploads.js` | `/api/classes*`、`/api/students*`、`/api/students/import*` |
| 记录 `#records`（默认显示讲义记录）、`#records/lectures`（讲义记录，含后台任务和生成历史）、`#records/quizzes`（出题记录）、`#records/grading`（阅卷记录）、`#records/experiments`（开发版固定对照） | `navigation.js`、`jobs.js`、`traces.js`、`quizzes.js`、`grading.js`、`evaluation.js` | `/api/jobs*`、`/api/generation-runs*`、`/api/quizzes`、`/api/grading`、`/api/lecture-experiments*` |
| 设置 `#settings`（外观、快速配置、语言模型、视觉模型、嵌入模型、服务检测、Agent；数据与备份、隐私说明、关于知页） | `settings-nav.js`、`model-settings.js`、`agents.js`（三个开关与工具调用检测）、`shell.js`（外观选项、数据与关于两栏接客户端的 `zhiyeDesktop.info()` 和 `menu.run()`）、`theme-init.js`（外观选择存在 `localStorage`，写到 `<html>` 的 `data-theme`、`data-accent`、`data-text`、`data-reading`、`data-motion`） | `/api/health`、`/api/model-settings*`、`/api/agents`、`/api/agents/check` |
| 顶部课程、班级下拉框和「全部课程」入口（首页、备课、出题、阅卷、课程、班级） | `context.js` | `/api/courses`、`/api/workspace-scope` |
| 新手引导（正式版首次在首页自动出现，共 7 步，完成或跳过后记录结果） | `tour.js`、`tour.css` | `GET /api/onboarding`、`POST /api/onboarding/tour` |

讲义工具栏与弹窗：

| 前端脚本 | 后端模块 | 功能 |
| --- | --- | --- |
| `reviews.js`、`handoff.js` | `lecture/reviews.py` | 版本切换、编辑与复核。在「交给学生前」查看检查结果，点「标记为已复核」，或点「编辑正文」修改后保存 |
| `section-editor.js` | `lecture/sections.py` | 按章节生成候选并另存修订 |
| `design-review.js` | `lecture/designed.py` | 确认课堂设计：预览、改时间 / 重点 / 题干答案、按意见重做、确认后开始写详案（`/api/lesson-designs/<记录>` 及其 `check`、`expand`、`revise`）；一份设计只能确认或重做一次，之后只读并指向它的讲义或新版设计；首页「下一步」和备课页从 `/api/lesson-designs/pending` 提示待确认的设计 |
| `traces.js` | `lecture/runs.py` | 查看生成输入、失败重试、一次重发全部「服务重启中断」的记录 |
| `deletion.js` | `deletion.py` | 删除前的确认弹窗：列出将一并删除的内容，删学生时要输入姓名 |
| `profile-comparison.js`、`lecture-comparison.js` | `course/profiles.py`、`lecture/comparisons.py` | 画像对照、讲义比较 |
| `quizzes.js`（配套出题） | `quiz/quizzes.py` | 以当前讲义版本出题 |
| `presentations.js` | `slides/presentations.py` | 生成课件、旧记录的预览与按页微调；按课堂设计排版的课件和 v4 记录交给 `slide-editor.js` |
| `slide-editor.js`（`window.slideEditor`） | `slides/slide_editor.py` | 在线修改课件，两条路线共用：按段上移下移、放映时跳过、删除与恢复、直接改标题 / 要点 / 提问 / 学案笔记 / 题目，压到约 N 页，历史版本与恢复原稿，写意见让模型改一段或整份（先对比再采用）；页面缩略图就是下载文件读回的 SVG |
| `packages.js` | `render/packages.py` | 导出授课包，显示已有练习与课件数量 |

前端约定：`app.js` 定义 `$`、`api`、`el` 和共享状态（`lastResult`、`busy`、`topics` 等），后加载的脚本直接使用。`context.js` 提供 `window.workspaceScope`（当前课程、班级、`classOf()`、`refresh()`、`ready`），选择存在服务端（`GET`/`PUT /api/workspace-scope`，`workspace_settings` 表的 `workspace_scope`），浏览器 `localStorage` 只作后备，并把旧版本记下的选择迁到服务端一次。跨模块通过事件同步：`scope-changed`（课程或班级切换，`detail` 为来源；`refresh` 表示只是数据刷新）、`lecture-version-changed`（讲义或忙碌状态变化）、`workspace-context`（备课目录变化）、`grading-record-shown`（阅卷记录显示）。讲义对象为 `#student` 的值：学生编号或 `class:<班级编号>`，由 `window.lectureTarget()` 转成请求字段。资料区 `#resource-workspace` 只有一份，`uploads.js` 按路由移入课程或班级的资料标签。修改 DOM ID、脚本顺序或共享函数时，要同时检查依赖它的页面。`usability.css` 之后依次加载 `rich.css`（公式、表格、图、实时预览、批量窗口）和 `motion.css`（动效，最后加载）。`app.js` 里的 `renderMarkdown` 负责公式（KaTeX，位于 `static/vendor/katex/`）、表格和图占位，所有讲义预览共用。`pwa.js`、`sw.js`、`manifest.webmanifest` 提供可安装外壳，`/api/` 不缓存。`agent-trace.js` 提供 `window.agentTrace.render(record, {open, title})`，把 Agent 的处理记录画成可折叠的「处理过程」，阅卷、备课、出题三页共用。

## 3. 后端模块

后端代码在 `server/`，按功能分包；`server/` 本身在导入路径上，模块之间写全名（`from lecture.design import …`）。根目录只放入口和跨功能的模块：`app.py`、`init_db.py`、`edition.py`、`paths.py`（程序文件位置：`prompts/`、`seed/`）、`workspace.py`、`deletion.py`。新增子目录要带 `__init__.py`，打包脚本按它决定带哪些目录。

| 子目录 | 内容 |
| --- | --- |
| `lecture/` | 课堂设计、提示组装、分章节写作、检查、教师审核、生成记录与任务队列 |
| `slides/` | 课件分页、排版、模板、PPTX 导出与视觉审查 |
| `quiz/` | 出题与阅卷 |
| `course/` | 课程、班级、学生与画像、备课任务、知识点库、一键备课 |
| `retrieval/` | 资料上传、图片识读与检索 |
| `llm/` | 模型调用、嵌入、模型设置、并发与实时正文 |
| `render/` | 公式、图、导出、学案与授课包 |
| `agents/` | 三个 Agent 与它们共用的循环、开关和工具调用检测 |

**课程、学生与资料**

| 模块 | 职责 |
| --- | --- |
| `course/courses.py` | 预置课程任务、预置课程与演示班级（`PRESET_COURSES`）、课程类别判断 |
| `course/classes.py` | 课程 → 班级 → 学生：课程与班级增改、选课（一门课程每名学生只在一个班）、班级画像汇总（`class_state` 规则）、班级讲义上下文、一次性迁移 `ensure_course_structure`；知识点库同名规则 `name_key` / `library_names`（全角半角、空格、大小写不计），备课、识别确认、新增改名和 CSV 导入共用 |
| `course/catalog.py` | 合并预置与自建备课（每份属于一门课程，`course_id`）；课程备课从知识点库勾选（`knowledge_ids`），新名称加入知识点库；复制；把课程或班级资料收录为知识点材料（班级资料带 `class_id`） |
| `course/knowledge.py` | 课程知识点库与知识点识别：按页或标题切片、去页眉页脚、找编号标题（规则），模型细分（`prompts/knowledge-recognition-v2.md`，附库中已有名称以便沿用），草稿 `knowledge_drafts`，教师确认后写入知识点与资料片段；后台队列 `KnowledgeQueue` 与其他模型调用共用并发闸门 |
| `course/profiles.py` | 学习证据、掌握状态、修改历史与画像对照；证据写入须教师确认；学生档案的接口（`register_profiles`） |
| `course/roster_import.py` | 学生名单与学习证据 CSV 的预览、指纹校验和整批事务导入；证据按名称对应课程知识点库（`classes.library_ids`），指纹只覆盖文件涉及的学生与知识点 |
| `deletion.py` | 删除上传资料、学生、讲义（含其生成记录）、阅卷记录：先返回影响范围预览；有进行中的任务或属于实验对照的记录时拒绝；删学生要输入姓名确认，同时清掉画像证据、练习与课程任务里的引用 |
| `retrieval/uploads.py`、`retrieval/assets.py`、`retrieval/vision.py` | 文件与网址导入、正文与图片提取、图片规范化与指纹、视觉模型识读 |

**检索与讲义生成**

| 模块 | 职责 |
| --- | --- |
| `retrieval/engine.py`、`llm/embed.py` | 按结构分块（类型、小标题）与增量索引；向量检索（余弦，pgvector 可替换）和整门课检索（BM25 与向量加权 RRF、三组查询、相关性下限、保底片段、教师保留，`hybrid_search`）；页面默认的「本课知识点全部资料 + 整门课补充」（`anchored_search`：本课资料按精确查询整份给，学情查询在整门课里补充、不含后面的章节；学情检索 Agent 找到、教师保留的片段作为 `supplements`（`{key: 理由}`）传入，用途写成「学情补充：<理由>」（取材版本 `anchored-v2`）；超出 16000 字时才在本课资料里按目标选节选；章节边界 `later_points`）；一键备课的知识点建议（`suggest_points`）；嵌入客户端 |
| `course/quick_start.py`、`static/quick-start.js` | 一键备课：教师写本课重点（可选「本课在哪一章」），在课程知识点库里建议知识点，教师增删后按课程页同样的方式保存备课（`catalog.save_task`），建议与教师改动记在备课的 `payload.quick_start`；重点发给嵌入服务前删去本课程学生的姓名 |
| `lecture/lecture_policy.py` | 本次讲解安排、证据提醒、材料与上下文字符预算（检索快照里学情检索 Agent 的请求体不计入，也不发给讲义模型） |
| `lecture/teaching.py` | 授课设置校验与篇幅规则 |
| `lecture/prompts.py`、`prompts/` | 组装请求、只序列化一次并计算 SHA-256、标记提示词版本；一对一的请求把学生姓名换成「该生」（`without_name`，出题、章节修改、课件同样调用） |
| `lecture/jobs.py`、`lecture/runs.py` | 有界任务队列（多工作线程、批量额度）、取消与重试、重启恢复；运行记录与讲义同事务保存 |
| `llm/gate.py` | 模型并发闸门：全进程共用，`MODEL_CONCURRENCY` 个额度；额度为 1 时等同原来的全局锁 |
| `lecture/design.py` | 课堂设计（`lesson-design-v1`）：解析模型给出的 JSON（含 LaTeX 反斜杠修复）、校验结构 / 时间 / 数量 / 引用（`hard` 不可用，`soft` 提醒），以及目标与检验题是否对应（`objective_gaps`）、练习是否重抄前面题目的数据（`repeated_items`）、答案是否写成整段、一对一辅导里的班级课用词、同一结果前后写的值是否一致、板书上的结果是否是题目算出的（`mismatched_values`、`board_slips`）、目标是否由练习或作业检验、老师和学生用不上的写法（`wording`：关于数据或生成过程的话、省略号、英文缩写）；`audience` 记录对象（student / class / general）；题目显示名、各环节篇幅上限；把设计排成教师详案的各部分（要点、课堂流程表、环节、题目块、板书、作业）。题目块 `item_block` 是所有文档共用的唯一出处 |
| `lecture/designed.py` | 默认写作方式（`designed-v1`）：课堂设计 → 校验，结构有错整份重做、只有提醒则局部修正（`design-patch`，按编号合并）→（可停下等教师确认）→ 新授 / 例题 / 重点环节各一次调用（并行）→ 程序拼装；确认、检查、按意见重做的接口 |
| `lecture/style.py` | 文本指标：系统话术、免责声明、旁白、套话、排比、汉字数量、重复片段；用于环节重写的依据、程序检查的「表达提醒」 |
| `lecture/sectioned.py` | 旧版分章节生成：大纲 → 各章节单独调用（有空闲额度时并行）→ 校验、重写一次 → 拼接 |
| `llm/repair.py` | 出题与课件的结构化输出未通过校验时，带问题自动重试一次 |
| `llm/qwen.py`、`llm/model_runtime.py` | OpenAI 兼容调用（含流式 SSE）、错误分类、超时；回复带 `tool_calls` 时允许正文为空（`ModelResult.tool_calls`），Agent 的请求用自己的错误提示；429 / 5xx / 连接中断按 `MODEL_RETRIES` 等待后重发（优先用 `Retry-After`），流式输出开始后不重发 |
| `llm/progress.py` | 运行中的实时正文（仅内存、仅显示），供 `/api/jobs/<id>/stream` 推送 |
| `lecture/quality.py` | 章节、篇幅、引用编号、范围与已知问题词语检查；新流程追加算式复算、图与公式标记；按课堂设计生成的讲义改查环节结构，并加入 `design.report` 的时间 / 数量 / 目标 / 讲解安排检查和表达提醒 |
| `render/mathcheck.py` | 重算纯数字等式、把写出的解代回方程；不认识的式子跳过 |
| `render/figures.py` | 结构化图：校验 JSON 数据并绘制为 SVG / PNG（概率树、数轴、等式变形、函数图像、柱状对比） |

**Agents**

外层顺序仍由各自的宿主模块编排，Agent 在其中一步里运行，只用只读工具，结果交回宿主校验、保存。

| 模块 | 职责 |
| --- | --- |
| `agents/loop.py` | 共用循环 `run_agent`（`Tool`、`Limits`、`Outcome`、`ToolError`）：每一步拼出完整请求，序列化一次、记 SHA-256 后再发送（不开流式），每次调用模型单独申请 `GENERATION_LOCK`；执行模型要求的工具，出错时把错误作为工具结果交还；结束条件是调用结束工具、达到步数 / tokens / 用时上限、连续两次同样的调用（`stalled`）或只回文字（提醒一次后仍不调用工具，`no_tool`）；最后一步只提供结束工具，调用没有提供的工具时不执行并多给一步（只给一次）。`Outcome.record()` 是页面上的处理记录（每步的工具、参数、300 字以内的结果摘要、tokens、用时），请求体另行返回给宿主存档 |
| `agents/settings.py` | 三个开关（`workspace_settings` 的 `agents` 键，默认都开）与工具调用检测结果（按服务地址和模型记住最近 4 个）；`ready(kind)` 返回能不能运行和不能运行的原因；`/api/agents`、`/api/agents/check`。检测本身是 `llm/model_settings.probe_tools`：只带一个工具的小请求，看回复里有没有 `tool_calls`，测试语言模型时也会做 |
| `agents/grading.py` | 阅卷 Agent（`grading-agent-v1`）：`reasons` 按规则挑题（待核对、推导答案、部分分、`mathcheck` 对不上）；通读（`grading-triage-v1`，提示词 `agent-grading-triage-v1.md`，最多 4 步，工具 `get_reference`、`recompute`、`pick_questions`，另挑最多 `EXTRA_PICKS` 题）；逐题（提示词 `agent-grading-v1.md`，每题 6 步，整份 `PAPER_STEPS` = 40 步，工具 `reread_region`（裁剪放大后用 `grading-reread-v1.md` 重新识读）、`get_reference`（`reference_for`：按题号截取上传答案的那一段，连同第 1 题前面的总说明 `reference_general`，最多 600 字）、`recompute`、`student_history`（选了学生才有）、`submit_grade`、`escalate`）。提交的评分按 `quiz/grading.py` 的 `parse_result` 规则校验；改分依据的识读和第一遍不一致（`plain_answer` 比较）时改为交教师（`conflicting`） |
| `agents/retrieval.py` | 学情检索 Agent（`learner-retrieval-agent-v1`，提示词 `agent-learner-retrieval-v1.md`）：`wanted` 判断要不要跑（anchored、有画像、本课知识点有「需要补充」或「部分掌握」的证据或有教师备注）；`build_library` 只收本课和之前的知识点（同一章按 `(position, id)` 截到本课最后一个知识点）；工具 `list_points`、`get_evidence`、`search_course`（本课以外、之前的资料，返回前 5 段）、`read_chunk`、`propose`（1—3 段，每段写 evidence 和 reason，须放得下 `room`）、`give_up`；8 步、6 万 tokens、180 秒。`Jobs` 是内存里的后台任务，每个页面上下文只跑一次、最多同时 3 个；`frozen` 生成讲义冻结用的记录 |
| `agents/quizcheck.py` | 出题核对（`quiz-check-v1`）：`check_set` 先逐题盲解（`quiz-solve-blind-v1.md`，只给题干和选项，同时最多 3 个），比对答案（单选比字母，其他按数值，计算题取每一问检验之前的最后结果），复算、查近似重复；只有查出问题的题交给 Agent（提示词 `agent-quiz-check-v1.md`，每题 6 步、4 万 tokens、180 秒），工具 `recompute`、`solve_again`（最多 2 次）、`correct_answer`（程序核对改后与盲解、解析一致才保存）、`accept`、`rewrite`（走 `quizzes` 的换题路径，每组最多三分之一，被别的题引用的不重出，新题再核对一次）、`flag`。每题结果写入 `verification`（`checked`、`accepted`、`corrected`、`rewritten`、`review`、`unchecked`） |

**审核、派生与评测**

| 模块 | 职责 |
| --- | --- |
| `lecture/reviews.py` | 修订版本、复核标记、并发冲突检查；旧版本留下的问题记录仍可读 |
| `lecture/sections.py`、`lecture/comparisons.py` | 章节候选与采用；讲义与版本比较 |
| `slides/presentations.py` | 课件请求、输出校验、导出、内部视觉审查与单页微调；按记录的 `export_version` 分流：新记录是教学段（`lesson-beats-v1`），旧记录照旧走 v2/v3 页面契约和原渲染器 |
| `slides/lesson_beats.py` | 模型改编课件 v4（提示词 `prompts/lecture-ppt-v4.md`）：模型只写教学段（导入、新授、例题、当堂练习、小结和课后作业），程序校验后转成课堂设计的结构，再由 `lesson_slides` 按所选模板排版；页数是目标不是契约；没写 `$` 的公式补上；界面上的修改走在线修改（`slide_editor.py`），原来的按段微调接口还在，只为兼容；看图自修不再用于这类记录 |
| `slides/slide_svg.py` | 网页预览：把下载的 PPTX 逐页读回成 SVG（背景、母版图片、形状、文字），预览和下载用同一个文件；模板母版图片经 `/api/presentation-templates/<id>/media/<name>` 链接 |
| `slides/ppt_story.py`、`slides/ppt_templates.py`、`slides/pptkit_export.py`、`slides/pptx_export.py` | 语义页面契约、模板白名单与映射、排版适配与 PPTX 导出；`build_lesson_pptx` 把按课堂设计排好的页面套到模板上 |
| `slides/lesson_slides.py` | 按课堂设计排版的课件（`lesson-slides-v4`，不含程序说明页）：从设计决定有哪些页、每页放什么、用多大字号、在哪里分页，以及每页的演讲者备注；按所选模板的画框分页，所以换模板页数可能不同；`page_range` 给教师用书的课堂流程表标页码（整段放映时跳过的注明）。`fit` 按教师要的页数依次走 `DENSER` 里的压页步骤（例题不单独放题目页、前测和练习不放答案页、学案填空不放答案页，拿掉的内容都在演讲者备注里），只走到够为止；标了跳过的段页面留在文件里（`show="0"`），页码不变，只是不计入放映页数。不调用模型 |
| `slides/deck_edits.py` | 在线修改的数据层：把设计（或 v4 记录转成的设计）展开成按段的视图，读回教师提交的整份状态并逐项校验（长度、例题至少一步、只能引用已有的来源编号、`$` 补定界），存成相对原稿的差异（顺序、跳过、各段文字、题目改动、新加和删掉的题、页数），排版前再套回设计；`changes` 列出与学案不同的地方，`keep_names` 让题目沿用学案的编号（删了练2，练3 还叫练3，新题接着编） |
| `slides/slide_editor.py` | 在线修改的接口：打开课件（按设计排版的讲义，或 `?run=` 指定的 v4 记录；更早的记录仍按页微调）、保存为新版本（`base_version` 过期返回 409）、恢复历史版本或原稿、提交修改意见（提示词 `prompts/slide-feedback-v1.md`，一段或整份，作为 PPT 任务排队，答案不合格重试一次）、查看候选并采用或放弃 |
| `slides/lesson_layout.py` | 上面那些页面的几何与绘制：每个模板的画框（`Frame`，按幻灯片高度的 1/720 计，4:3 母版就排 4:3 的页，不再把 16:9 的页缩进去）、按实际换行估算文字高度、页眉页脚、题目、分步解答、答案、作业、图示页，以及图的原生形状重画 |
| `slides/slide_quality.py` | 在保存好的课件文件上量读者会注意到的问题：文字互相压住、标题最后一行只剩一两个字、正文小于教室后排看得清的字号、学生看的页上出现来源编号或未转换的公式命令、公式中间可能断行、正文只占内容区上半部分；测试用，也可以 `python -m slides.slide_quality 文件.pptx` 直接看 |
| `render/mathtext.py` | LaTeX 转成 PowerPoint 里可编辑的文字：上下标、斜体字母、运算符间距、线性分式、学案填空（留空或填上答案） |
| `slides/ppt_aesthetics.py`、`render_ppt_slides.ps1` | PowerPoint 渲染与本机 Ollama 视觉审查（仅 Windows） |
| `render/handouts.py` | 按课堂设计生成的讲义的学生学案（留白版与含答案版）、教师用书（讲义正文、资料对照、答案速查和课后记录页；一对一辅导的学案和记录页按一名学生排），由程序从设计排版，不调用模型 |
| `render/packages.py` | 授课包：只读已保存记录。有课堂设计时组装学生学案、教师用书、生成记录与核对（AI 生成与不要发给学生的说明只写在这里），配套练习叫课后检测；否则组装教师手册、学生练习。Word 和 PPTX 在 ZIP 最外层，Markdown 版和清单在 `附件/`；`markdown_docx` 把 Markdown 排成 Word（含作答横线 `<!-- lines:N -->`） |
| `quiz/quizzes.py` | 出题、配套出题、题目校验、独立队列（生成通过校验、放开模型锁后调用 `check`，即出题核对）、导出；为阅卷提供题组答案与知识点映射；按课堂设计上的课按学习目标排出题计划（`objective_plan`，`/api/quizzes/plan` 预览）、带设计摘要（`design.quiz_view`）、退回照抄课上题目的题、统一符号写法；解析只留解法（`solution_only` 删去「对应学习目标」「与练1同类」之类的话）；解析里有改算过程（「等等，重新核验」）的退回重出；单题换题与教师修改另存新记录；答案算式复算提醒（只在出题页显示） |
| `quiz/grading.py` | 阅卷任务、识读与评分校验、证据草稿、按学习目标汇总建议分；第一遍（`GRADE_PROMPT`）结果存为 `first_pass`，识读时把每页图片存进 `grading_pages`，再交给阅卷 Agent（状态 `checking`，进度写进 `agent_trace`）；上传时选的学生（`student_id`）带进证据草稿 |
| `lecture/evaluation.py` | 当前版本固定对照 |
| `render/rendering.py`、`llm/model_settings.py`、`llm/model_import.py` | 安全渲染与图片附录；模型配置的查看、测试与保存；快速配置（识别粘贴的配置、检测本机模型服务、读取模型列表，只填表单不保存） |
| `edition.py` | 是否在桌面客户端里运行（`ZHIYE_EDITION=release`：空库、无预置课程）与数据目录（`ZHIYE_DATA_DIR`，存放 `.env` 和 `.runtime/`，默认项目根目录）；`app.py`、`init_db.py`、`course/catalog.py`、`slides/presentations.py` 共用 |
| `render/richdoc.py` | 导出用：LaTeX 转 Word 原生公式、图转图片、表格；`render/exports.py` 与 `render/packages.py` 共用 |
| `render/exports.py` | 讲义原稿与教师修订稿的下载（Markdown、纯文本、HTML、Word） |
| `workspace.py` | 存在数据库里的工作空间设置：新手引导是否看过、页面顶部最后选的课程与班级 |
| `retrieval/api.py` | 检索索引的接口：各知识点的索引状态、建索引、把上传资料收录为材料 |

## 4. 关键流程

### 4.1 生成一份讲义

```mermaid
sequenceDiagram
    participant UI as 讲义页
    participant API as app.py
    participant DB as PostgreSQL
    participant Q as jobs.py
    participant M as qwen.py
    UI->>API: GET /api/context
    API->>DB: 读取画像、诊断、材料
    API-->>UI: 上下文、讲解安排、范围检查
    UI->>API: POST /api/jobs
    API->>API: finalize_context 与 prepare_request
    API->>DB: 保存冻结输入、SHA-256 和排队任务
    API->>Q: 加入队列
    Q->>M: 持有生成锁后调用模型
    M-->>Q: 正文与用量，或分类错误
    Q->>DB: 程序检查后保存讲义，或记录失败
    UI->>API: 轮询 GET /api/jobs/{id}
    API-->>UI: 状态与讲义编号
```

默认写作方式（`designed-v1`）在「调用模型」这一步分成两段：

```mermaid
flowchart LR
    R["冻结的请求<br/>只要课堂设计"] --> D["design.py 校验<br/>结构错误整份重做一次<br/>只有提醒则局部修正一次"]
    D --> S{"先让教师确认？"}
    S -->|是| C["设计记为已完成的生成记录<br/>教师查看、修改或要求重做"]
    C --> E["确认后另建任务<br/>上下文带确认后的设计"]
    S -->|否（含批量）| W
    E --> W["新授 / 例题 / 重点环节<br/>各调用一次，并行"]
    W --> A["程序拼装教师详案<br/>题目、提问、板书取自设计"]
    A --> Q["程序检查后保存讲义<br/>context.lesson_design 留存设计"]
```

环节请求由冻结请求、冻结上下文（`context.designed`，含当时的环节提示词）和设计推导，逐次的 SHA-256 记在 `response_metadata.stages`。确认后的任务沿用原请求字节，上下文里的 `designed.confirmed` 记录设计、来源记录和是否被教师改过；「按原输入重试」因此不会重新向模型要设计。

要点：输入先冻结再发送；向量模式在知识点范围内检索并记录命中片段；无画像模式不发送个体诊断；图片只以解析文字进入上下文；生成不修改学生状态；「按原输入重试」复用冻结字节，「重新生成」读取当前数据。

### 4.2 教学闭环

```mermaid
flowchart LR
    CSV["CSV 导入<br/>roster_import"] --> PF[("学生画像与证据")]
    PF --> LEC["生成讲义<br/>冻结画像快照"]
    LEC --> QZ["配套出题<br/>quiz-v1+lecture-v1"]
    LEC --> PPT["授课 PPT"]
    LEC --> PKG["授课包<br/>packages"]
    QZ --> PKG
    PPT --> PKG
    QZ --> GR["阅卷<br/>使用题组答案"]
    GR --> DR["证据草稿<br/>按知识点分组"]
    DR --> TC["教师逐条确认"]
    TC --> PF
```

授课包与证据草稿都不调用模型；只有教师确认才写画像，「保留原判断」只记录证据。题组保存题号与知识点的映射，阅卷借此把题目归到知识点。

### 4.3 授课 PPT

新记录（`lesson-beats-v1`）：模型写教学段，排版交给按课堂设计排版的同一套代码。

```mermaid
flowchart LR
    L["讲义版本"] --> P["presentations.py<br/>请求"]
    P --> M4["模型<br/>lecture-ppt-v4 教学段"]
    M4 --> BT["lesson_beats.py<br/>校验、补公式定界、转成设计结构"]
    BT --> LS4["lesson_slides.py<br/>按模板画框分页"]
    LS4 --> B4["build_lesson_pptx<br/>可编辑 PPTX"]
    B4 --> SV["slide_svg.py<br/>网页预览"]
    B4 --> E4["在线修改<br/>slide_versions 新版本"]
```

旧记录（`pptkit-classroom-v1/v2`、`pptx-v1`）照旧按原契约和原渲染器导出，也照旧按页微调和看图审查：

```mermaid
flowchart LR
    L["讲义版本"] --> P["presentations.py<br/>请求与输出校验"]
    P --> S["ppt_story.py<br/>语义契约"]
    S --> A["pptkit_export.py<br/>模板适配"]
    T["ppt_templates.py<br/>模板与映射"] --> A
    A --> O["可编辑 PPTX"]
    O --> R{"Windows 且有<br/>PowerPoint 与 Ollama"}
    R -->|是| V["渲染页视觉审查<br/>最多修改两轮"]
    R -->|否| F["交付课件"]
    V --> F
    F --> E["单页微调候选<br/>采用后成为新版本"]
```

按课堂设计生成的讲义另有一条不调用模型的路线：

```mermaid
flowchart LR
    D["课堂设计<br/>lectures.context.lesson_design"] --> LS["lesson_slides.py<br/>分页与备注"]
    LS --> LL["lesson_layout.py<br/>绘制"]
    M["mathtext.py<br/>公式转文字"] --> LL
    LL --> B["pptkit_export.build_lesson_pptx<br/>套模板与版式检查"]
    B --> O2["可编辑 PPTX"]
    LS --> H["handouts.teacher_book<br/>课堂流程表的课件页码"]
```

**在线修改**（按设计排版的课件和 v4 记录共用 `slide-editor.js`）：改的是教学段的数据，不是 PPT 里的文本框；每次修改存为 `slide_versions` 的一个新版本，程序按最新版本重新排版，所以编辑器里的缩略图、下载的文件和授课包里的课件是同一份。按设计排版的课件改了以后，学生学案和教师用书不变，教师用书的课堂流程表按当前版本标页码，并注明哪些地方「与学案不同」。写意见让模型改时，候选作为一次 PPT 任务（上下文里有 `slide_feedback`，不计入课件列表和授课包选项）保存，教师对比后采用才成为新版本；提意见之后课件又改过的候选不能直接采用。

新任务冻结模板 ID、模板 SHA-256、映射版本和完整请求；历史课件按原渲染版本导出。单页（v4 是单段）微调只让模型返回目标页或段，服务端合并后校验其他部分不变。v4 记录和按设计排版的课件一样，每次下载都按当前排版代码重新分页。学生看的页上不印 AI 提示和来源；来源只在封面备注里留一行，完整的生成记录在课件记录里。

### 4.4 上传资料进入讲义

```mermaid
flowchart TD
    F["本地文件 / 公开网址"] --> U["uploads.py"]
    U --> TXT["正文：存入上传库"]
    U --> IMG["图片：assets 与 vision 提取保存"]
    TXT --> KN["knowledge.py<br/>识别知识点 → 教师确认"]
    KN --> MT[("materials 表")]
    TXT --> C["catalog.py<br/>收录到知识点"]
    C --> MT
    MT --> SQL["精确 SQL 取材"]
    MT --> IDX["retrieval 与 embed<br/>分块索引"]
    IDX --> VS["向量检索"]
    IMG --> VR["视觉模型识读"]
    VR --> SEL["教师选择解析"]
    SQL --> CTX["生成上下文"]
    VS --> CTX
    SEL --> CTX
```

上传不等于进入课程：识别出的知识点经教师确认后，片段以 `upload:<id>#p起-止`（PDF 页）或 `#s起-止`（文本段）写入 `materials`；也可整份显式收录（来源记为 `upload:<id>`）。课程备课勾选知识点库中的知识点，材料按知识点取用，所以同一知识点的片段服务于所有勾选它的备课。上传记录带 `course_id` / `class_id`：课程资料全班共用，班级资料收录后 `materials.class_id` 有值，`retrieval.SCOPE` 和 `scoped_materials` 只在为该班或班内学生生成时取用。引用编号：`[M编号]` 课程材料，`[V编号]` 图片解析，`[K编号]` 只用于定位本次讲解安排。

### 4.5 三个 Agent 接在哪里

```mermaid
flowchart TD
    subgraph 备课
      C["读取课程资料依据<br/>GET /api/context"] --> L["POST /api/retrieval/learner-agent<br/>agents/retrieval.py（后台）"]
      L --> K["页面勾选的片段<br/>+ learner_agent_id"]
      K --> J["POST /api/jobs<br/>anchored_search(supplements)"]
      J --> S[("generation_runs<br/>context.retrieval.learner_agent")]
    end
    subgraph 出题
      QG["QuizQueue<br/>生成与 parse_questions"] --> QC["quizcheck.check_set<br/>盲解、比对、复算、查重"]
      QC -->|查出问题的题| QA["出题核对 Agent"]
      QA -->|rewrite| QR["换题路径<br/>新题再核对一次"]
      QC --> QS[("quiz_jobs<br/>result.verification、agent_trace、agent_requests")]
    end
    subgraph 阅卷
      GR["识读 read_document<br/>页面图片存进 grading_pages"] --> GF["第一遍 GRADE_PROMPT<br/>first_pass"]
      GF --> GT["agents/grading.py<br/>规则挑题、通读另挑"]
      GT --> GQ["逐题 Agent"]
      GQ --> GS[("grading_jobs<br/>result、agent_trace、agent_requests")]
    end
    L --> LOOP["agents/loop.run_agent<br/>每步冻结请求，单独申请 GENERATION_LOCK"]
    QA --> LOOP
    GT --> LOOP
    GQ --> LOOP
```

- 三处都先问 `AGENTS.ready(kind)`：在设置里关闭、或当前模型不支持工具调用时不进入 Agent，原因写进记录，显示在结果旁。出题核对的开关在提交题组时就冻结进上下文（`answer_check`）；开着但模型不支持工具调用时，程序初查照做，查出问题的题直接标「请核对」。
- **学情检索不挡住讲义。** 备课页读取资料依据后在后台启动，页面轮询 `GET /api/retrieval/learner-agent/<id>`，找到的片段默认勾选。生成时页面带上 `learner_agent_id`，`app.learner_supplements` 只认同一个讲义对象的那次运行，把教师保留下来的片段和它们的理由交给 `anchored_search`，处理记录和每步请求（`frozen`）随检索快照冻结；没找完、服务重启过或对象不同，片段按「教师保留」处理。
- **出题核对在模型锁外面。** 题组通过校验后 `QuizQueue._checked` 调用 `check_set`，进度写进 `quiz_jobs.agent_trace`（页面显示「正在核对答案（5/10）」）；核对出错时题组照常保存为成功，`agent_trace.failed` 写明「本组题未核对」。
- **阅卷 Agent 失败或超限时保留第一遍。** 没核对完的题记为 `unfinished`（「未核对完，沿用第一遍」）；改分依据的识读和第一遍不一致时记为交教师（`escalated`），不计分。证据草稿仍按最终结果生成，由教师逐条确认。

## 5. 任务队列与锁

| 对象 | 说明 |
| --- | --- |
| `TASKS`（`jobs.JobQueue`） | 讲义、章节调整、PPT、固定对照共用；工作线程数等于模型并发数，单份提交最多「并发数 + 3」个未完成任务，批量提交最多 80 个 |
| `QUIZZES`（`quizzes.QuizQueue`） | 出题独立队列，最多 4 个未完成任务 |
| 阅卷工作线程 | 每次处理一个阅卷任务（识读、第一遍、阅卷 Agent 复查，状态依次是 `reading`、`grading`、`checking`），状态存 SQLite |
| `LEARNER_JOBS`（`retrieval.Jobs`） | 学情检索 Agent 的后台任务，只在内存里：每个页面上下文（讲给谁、哪节课、目标）一个，同时最多 3 个，最多记 40 个；服务重启后页面重新读取时再跑 |
| `GENERATION_LOCK`（`gate.ModelGate`） | 同进程所有语言模型调用共用的并发额度（默认 3）；每个任务占一个，分章节写作再借用空闲额度；Agent 每一步、每次盲解各申请一次，不在整个循环期间占着 |
| `vision.VLM_LOCK` | 上传识图、阅卷识读与 PPT 视觉审查互斥 |

服务启动时把未完成的讲义、出题和对照任务标为中断、阅卷任务（包括正在复查的）标为失败，不自动重发模型请求。只适用于本机单进程，不支持多 worker。

## 6. 数据存储

**PostgreSQL**（库名固定为 `lecture_demo_prototype`，表结构见 `server/schema.sql`）

| 表 | 用途 |
| --- | --- |
| `students`、`knowledge_points`、`course_tasks`、`knowledge_aliases` | 学生、知识点、自建备课副本、副本诊断身份映射 |
| `courses`、`classes`、`class_students`、`class_profile_history`、`schema_migrations` | 课程、班级与班级特点、选课（`UNIQUE(course_id, student_id)`）、班级特点修改历史、一次性迁移记录 |
| `workspace_settings` | 整个工作空间的小设置（键值，`jsonb`）：`workspace_tour` 新手引导看完或跳过的记录；`workspace_scope` 顶部选中的课程和每门课最近选的班级；`agents` 三个 Agent 的开关和工具调用检测结果 |
| `student_knowledge`、`learning_evidence`、`knowledge_state_history`、`student_profile_history` | 当前掌握状态、证据与历史 |
| `materials`、`material_chunks` | 课程材料与向量分块 |
| `lectures`、`lecture_revisions`、`lecture_issues` | 讲义原稿、修订与问题；班级讲义 `student_id` 为空、`class_id` 有值（`generation_runs`、`quiz_jobs` 同理） |
| `slide_versions` | 在线修改课件的版本：讲义、v4 记录（按设计排版的课件为空）、相对原稿的差异、说明、来自哪次修改意见；最新一行就是预览、下载和授课包用的版本。删讲义或删记录时一并删除 |
| `generation_runs`、`generation_jobs` | 冻结输入、运行结果、排队状态（讲义、章节、PPT 共用）。成功的记录必须关联讲义，唯一的例外是等待教师确认的课堂设计（`response_metadata.operation = 'lesson_design'`，约束 `generation_runs_result_check`）。学情检索 Agent 的处理记录和每步请求冻结在 `context.retrieval.learner_agent` |
| `quiz_jobs` | 题组任务、冻结输入与结果；出题核对的进度与处理记录 `agent_trace`、每步请求 `agent_requests`（都是 `jsonb`，可为空），每题的核对结果在 `result` 的 `verification` 里。旧题组没有这些字段，照常打开 |
| `lecture_experiments`、`lecture_experiment_cells` | 当前版本固定对照 |
| `material_assets`、`generation_run_assets` | 图片资产辅助表（上传图片实际存在 SQLite） |

**本地文件**（`.runtime/`，已被 git 忽略）

| 位置 | 内容 |
| --- | --- |
| `uploads.sqlite3` | 上传原件与正文、提取的图片、图片识读记录 |
| `grading.sqlite3` | 阅卷任务（`grading_jobs`）、提取文字、评分结果、所用题组与知识点映射；上传时选的学生 `student_id`（删除学生时清空）、第一遍结果 `first_pass`、阅卷 Agent 的处理记录 `agent_trace`、每步请求 `agent_requests`、版本 `agent_version`。`grading_pages` 存每份答卷的页面图片（任务、页码、标签、SHA-256、图片），供重新识读，删除阅卷记录时一并删除。旧版本的库在每次打开时补列建表，旧记录照常打开 |
| `ppt-aesthetics/` | PPT 视觉审查记录、送审副本与渲染图 |
| `.env`（项目根目录，设置了 `ZHIYE_DATA_DIR` 时在该目录） | 数据库与模型配置，含密钥 |

**桌面客户端**（`desktop/`，数据目录结构）

| 位置 | 内容 |
| --- | --- |
| `database/` | 自带 PostgreSQL 的数据库文件 |
| `database-secret.json` | 数据库用户 `zhiye` 的随机密码 |
| `workspace/` | 作为 `ZHIYE_DATA_DIR`：`.env`（模型配置）与 `.runtime/` |
| `logs/client.log` | 客户端、`pg_ctl` 和服务的输出 |
| `last-version.json` | 上次成功启动的客户端版本；升级未完成时还记着本次的升级前备份（`pending`） |
| `升级前备份-<旧版本>-<时间>/` | 升级前自动备份，格式同手动备份，最多保留 3 份 |
| `恢复前-<时间>/` | 「从备份恢复」时移开的原数据 |

## 6.1 桌面客户端

Electron（45.x，打包工具 electron-builder 26.18）主进程启动自带的 PostgreSQL 和 Python 服务（`app.py` 用 waitress 提供页面，单进程 16 个线程），再在窗口中打开服务页面。服务代码与网页版完全相同，客户端只通过环境变量传入数据库地址、端口、数据目录和版本。

| 文件 | 职责 |
| --- | --- |
| `src/main.js` | 窗口、应用菜单操作、启动页状态、IPC（检查发送方）、导航与权限限制、备份 / 恢复 / 更换数据目录、检查更新（可在「应用菜单」手动查询。每次启动成功后在后台自动查一次，是否提示由 `policy.offerRelease` 判断，开关与跳过的版本存在 `desktop.json`）、安全退出 |
| `src/runtime.js` | 启动顺序：数据目录与版本检查（`upgrade.prepare`）→ `Postgres` → `Backend.migrate`（`init_db.py`）→ `Backend.start`（`app.py`）→ 记录版本；重启与停止 |
| `src/upgrade.js` | `last-version.json`、版本比较、升级前备份（停库、复制、只留 3 份、失败即停）、拒绝降级、恢复前的版本检查 |
| `src/postgres.js` | 建库（`initdb`）、追加配置、`pg_ctl` 启停、连接地址 |
| `src/backend.js` | 服务环境变量（`serviceEnv`）、运行 `init_db.py` 与 `app.py`、等待 `/api/health` |
| `src/processes.js` | 清理继承的环境变量（`cleanEnv`）、运行子进程、结束进程树、Windows 短路径 |
| `src/paths.js`、`config.js`、`ports.js`、`logs.js`、`backup.js`、`policy.js` | 程序与数据位置、客户端设置、端口、日志、冷备份（逐个文件复制与删除）、导航与链接规则（均不依赖 Electron，有单元测试） |
| `src/preload.js` | 向启动页和服务页面提供 `window.zhiyeDesktop`。两者共用窗口控制、日志和数据目录入口。启动页通过它获取启动状态、重试、更换数据目录及备份和恢复。服务页面通过它调用应用菜单、重启服务、显示任务进度和系统通知 |
| `src/launcher/` | 启动页 |
| `scripts/stage.mjs`、`prune.mjs` | 准备 `build/resources`：便携 Python 及依赖（`prune.mjs` 删去 Tcl/Tk 与标准库测试，按平台只扫描原生库目录）、服务代码白名单（不含演示数据文件）、PostgreSQL |
| `scripts/smoke.mjs`、`dist.mjs`、`dev.mjs` | 无界面冒烟测试、打包、从源码运行 |
| `scripts/linux-sandbox.cjs` | Linux 上判断能否使用 Chromium 沙箱，不能时加 `--no-sandbox`；`dev.mjs` 调用它，打包时 `afterPack` 把程序改名为 `<名称>-bin`，原名换成启动脚本 |
| `scripts/deb-after-install.tpl` | .deb 的安装后脚本：`/usr/bin` 链接指向启动脚本、`chrome-sandbox` 总是设为 root 所有且 4755、装入 AppArmor 配置；基于 electron-builder 26.18 的模板（只改了 `chrome-sandbox` 那一段），`${…}` 由它替换，脚本里的 shell 变量不能写花括号 |
| `electron-builder.config.cjs` | 应用名、安装包名（含 .deb 包名 `zhiye`、依赖和推荐的中文字体）和安装选项，只构建正式版；`files` 排除 `node_modules/@embedded-postgres`，安装包里只有 `resources/postgres` 这一份 PostgreSQL |

## 7. 修改时的关联检查

| 修改内容 | 先看 | 同时检查 |
| --- | --- | --- |
| 页面或导航 | `index.html`、`navigation.js`、对应 JS/CSS | DOM ID、脚本顺序、共享事件、窄屏布局 |
| 备课副本 | `course/catalog.py`、`course-manager.js` | 知识点身份与别名、材料关联、复制、整章与按资料勾选（最多 20 个，超过时提示，不截断）、生成时自动保存、`frontend_regressions.cjs` 的 `lessonPageTicksWholeChaptersAndSavesWhenGenerating` |
| 学生画像 | `course/profiles.py`、`course/roster_import.py` | 证据确认路径、版本冲突、历史快照 |
| 课程与班级 | `course/classes.py`、`context.js`、`course-page.js`、`class-page.js` | 一门课一个班的约束、班级讲义的匿名上下文、班级资料范围、`scope-changed` 监听者、`test_classes.py` |
| 上传与识图 | `retrieval/uploads.py`、`retrieval/assets.py`、`retrieval/vision.py` | SQLite 结构、收录接口、图片指纹 |
| 知识点库与识别 | `course/knowledge.py`、`knowledge.js`、`course-manager.js` 的勾选列表 | 草稿版本（`version`）与确认、同名合并、`renumber` 的章节排序、来源片段格式 `#p起-止`（`sourceHref` 据此跳页）、`test_knowledge.py` |
| 检索 | `retrieval/engine.py`、`llm/embed.py`、`app.get_context()`、`app.hybrid_scope()`、`retrieval.js` | 索引更新（`INDEX_FORMAT`）、整门课范围与班级资料、检索快照、无画像模式（不发学情查询）、查询不带学生姓名、教师保留的 `key@hash` 与过期提示、anchored 的整份资料与 16000 字上限（`MATERIAL_BUDGET`，节选按 `GAP` 留出「……」的位置）、`test_hybrid_retrieval.py`、`test_quick_start.py` |
| 一键备课 | `course/quick_start.py`、`retrieval/engine.py` 的 `suggest_points`、`quick-start.js`、`index.html` 的 `quick-start-dialog` | 建议规则 `SUGGEST_*`、章节边界、保存与课程页一致（`save_task`）、`payload.quick_start` 记录、`test_quick_start.py`、`frontend_regressions.cjs` 的 `quickStartSendsTheConfirmedPoints` |
| 讲义结构与篇幅 | `lecture/lecture_policy.py`、`lecture/teaching.py`、`lecture/prompts.py` | `lecture/quality.py`、字符预算、历史版本 |
| 新的模型请求 | 组装请求的模块 | 带学生信息的请求体序列化前过一遍 `prompts.without_name(…, learner_name(context))`，在 `test_name_privacy.py` 里补一条 |
| 队列与重试 | `lecture/jobs.py`、`lecture/runs.py`、`llm/gate.py`、`jobs.js` | 取消、并发额度的获取与释放、失败状态、重启恢复 |
| 删除数据 | `deletion.py`、`deletion.js` | 阅卷记录连同 `grading_pages` 的图片一起删，删学生时清空阅卷记录里的 `student_id`；新增引用学生、讲义、上传资料或阅卷记录的表时，同时改 `deletion.py` 的删除顺序和预览计数，并在 `test_deletion.py` 里补一条 |
| 课堂设计与按环节写作 | `lecture/design.py`、`lecture/designed.py`、`prompts/lecture-design-*.md`、`lecture-subject-*.md`、`design-review.js` | 设计的字段要同时改校验、排版和提示词里的 JSON 格式；`validate` 对自己的输出再校验结果不变（教师修改后重新提交依赖这一点）；`prompts.designed_view` 决定模型能看到的上下文；`sections.prepare_section` 的调整请求；`test_lesson_design.py` |
| 分章节生成（旧版） | `lecture/sectioned.py`、`prompts/lecture-sectioned-*.md` | 冻结上下文里的 `sectioned`、章节配额与篇幅检查一致、`test_pipeline_v3.py` |
| 公式与图 | `render/figures.py`、`render/richdoc.py`、`app.js` 的 `renderMarkdown` | 网页、HTML、Word、纯文本四种输出，`prompts/lecture-format-rich-v1.md` 里的图格式 |
| 审核与章节调整 | `lecture/reviews.py`、`lecture/sections.py` | 版本锁、复核标记、引用检查、旧记录仍能读取和下载 |
| PPT | `slides/presentations.py`、`slides/lesson_beats.py`、`slides/ppt_story.py`、`slides/pptkit_export.py`；按课堂设计排版的课件另有 `slides/lesson_slides.py`、`slides/lesson_layout.py`、`render/mathtext.py`；预览是 `slides/slide_svg.py` | 模板版本、视觉审查、单页微调、`test_presentations.py`（旧记录）、`test_lesson_beats.py`（新记录）、`test_slide_editor.py`（在线修改、压页数、版本、修改意见）；排版改动后跑 `test_lesson_slides.py`、`test_slide_quality.py` 和 `test_slide_svg.py`（每个模板都要过版式检查和读者检查），并用 LibreOffice 渲染看一遍 |
| Agent | `agents/loop.py`、`agents/settings.py`，以及 `agents/grading.py`、`agents/retrieval.py`、`agents/quizcheck.py` 和对应的 `prompts/agent-*.md` | 工具只读，不写画像、不改已保存的记录；新工具的结果里有学生信息时过一遍 `without_name`，在 `test_name_privacy.py` 里补一条；改提示词要升版本号；关闭和不支持工具调用时都退回原流程；处理记录的字段变了要同时改 `agent-trace.js` 和三个页面；`test_agents.py`（循环）、`test_grading_agent.py`、`test_learner_agent.py`、`test_quiz_check.py`，前端回归里的 Agent 用例；改了页面上的操作，在无头客户端里点一遍 |
| 出题 / 阅卷 / 授课包 | `quiz/quizzes.py`、`quiz/grading.py`、`render/packages.py`、`render/handouts.py` | 冻结版本与 JSON 模式、题号映射、学生练习 / 课后检测与学生学案不含答案和来源编号、`packages.js` 的导出内容列表、`test_packages.py` 与 `test_lesson_design.py` |
| 模型配置 | `llm/model_settings.py`、`llm/model_import.py`、`llm/qwen.py`、`retrieval/vision.py`、`llm/embed.py` | 三个通道的区别、密钥遮蔽（导入结果不回传已保存的密钥）、已保存的密钥只在地址仍是同一服务时沿用（`model_settings.same_service`：协议、主机、端口相同；测试、读取模型列表、保存共用）、同一服务保留已配好的模型、重启生效、`test_model_settings.py`、`test_model_import.py` |
| 客户端空库 / 开发环境演示数据 | `edition.py`、`init_db.py`、`course/courses.py` 的预置课程、`index.html` 中的 `release` 分支 | 客户端空库可从零建课（`test_edition.py`）、`desktop/scripts/stage.mjs` 的文件白名单 |
| 桌面客户端 | `desktop/src/`、`desktop/scripts/` | `npm test`、`node scripts/smoke.mjs --dev`；新增服务环境变量要加进 `processes.cleanEnv` 的清理列表 |
| Linux 安装包与沙箱 | `desktop/electron-builder.config.cjs`、`scripts/linux-sandbox.cjs`、`scripts/deb-after-install.tpl` | `test/deb.test.js`、`test/linux-sandbox.test.js`；升级 electron-builder 时对照它的 `templates/linux/after-install.tpl` 和 `apparmor-profile.tpl`；打包后用 `dpkg-deb -c` / `dpkg-deb -e` 看权限和安装脚本 |

测试按功能命名为 `server/tests/test_<功能>.py`，例如 `test_quizzes.py`、`test_packages.py`、`test_teaching_loop.py`、`test_presentations.py`。
