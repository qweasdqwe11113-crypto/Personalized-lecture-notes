# 项目模块关联图

更新日期：2026-12-22

知页以 Flask 提供本地网页与 API，桌面客户端负责启动本机服务和数据库。源码启动入口见 [README](README.md)。

| 模块 | 位置与职责 |
| --- | --- |
| 服务与存储 | `server/app.py` 注册服务接口；`server/init_db.py` 与 `server/schema.sql` 初始化 PostgreSQL。 |
| 网页 | `server/templates/index.html` 加载 `server/static/` 下的脚本和样式；`navigation.js` 管理页面及记录标签。 |
| 课程与资料 | `server/course/` 管理课程、班级、画像及知识点；`server/retrieval/` 负责材料检索。 |
| 讲义与派生内容 | `server/lecture/` 管理讲义生成、队列和记录；`server/slides/` 负责课件；`server/quiz/` 管理出题和阅卷。 |
| 模型调用 | `server/llm/` 提供模型调用，`server/agents/` 提供 Agent 相关模块。 |
| 桌面客户端 | `desktop/` 启动本机服务与数据库，并管理窗口和备份。 |
| 测试 | `server/tests/` 包含服务端测试与前端回归用例，`desktop/test/` 包含桌面端测试。 |

## 后台任务与生成历史

- 「记录 → 讲义记录」由 `server/templates/index.html` 提供面板，`server/static/jobs.js` 在该标签页定时请求 `GET /api/jobs?active=1`。接口在 `server/app.py` 注册，由 `server/lecture/jobs.py` 从 `generation_jobs` 读取全部运行中和排队中的任务。空结果会清空并隐藏面板，`server/static/pages.css` 重排剩余栏目。
- `GET /api/jobs` 仍返回最近 12 条任务。生成历史由 `server/static/traces.js` 通过 `GET /api/generation-runs` 读取，独立于后台任务面板。
- 备课页的进度栏和后台任务面板通过 `POST /api/jobs/<job_id>/cancel` 取消排队或停止进行中的讲义生成。队列将任务记为已取消，同时在生成历史保留原输入和停止原因。讲义完成与停止共用任务行锁，先写入结果的一方生效。`server/llm/qwen.py` 响应停止信号，中断已建立的模型连接并停止后续请求。

## 讲义书签与评测

- 备课页右侧的书签由 `server/templates/index.html` 和 `server/static/workbench.css` 定义，`server/static/workbench.js` 管理备课列表、复核、AI 评估、课堂安排及版本的展开状态。没有打开讲义时显示「备课列表」。`server/static/lecture-list.js` 管理书签里的备课及讲义列表，并在选择条目时收起面板。复核项中的「安排」由 `server/static/handoff.js` 打开课堂安排书签。
- 「AI 评估」书签中的「AI 评估原稿」由 `server/templates/index.html` 和 `server/static/reviews.js` 提供。`POST /api/lectures/<lecture_id>/ai-evaluation` 由 `server/app.py` 调用 `server/lecture/ai_evaluation.py` 组织原稿、教学目标、引用节选和生成时的学情依据，并使用 `server/llm/qwen.py` 调用当前语言模型。新版报告保留各维度摘要，并附按优先级排序的修改清单。后端核验清单引文与原稿行号，复核接口和 JSON 导出返回同一报告。旧报告仍展示摘要。
- `server/schema.sql` 的 `lecture_ai_evaluations` 保存每份讲义最新一次有效的 AI 评估，随讲义删除。`GET /api/lectures/<lecture_id>/review` 随复核数据返回评估结果。`GET /api/lecture-evaluations/export` 用 `ai_evaluations` 和 `evaluations` 分别导出 AI 评估与已有人工记录。
