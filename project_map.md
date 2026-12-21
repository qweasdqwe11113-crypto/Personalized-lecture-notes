# 项目模块关联图

更新日期：2026-12-21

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

## 讲义评测

- 讲义复核栏中的「讲义评测」由 `server/templates/index.html` 和 `server/static/reviews.js` 提供。`GET /api/lectures/<lecture_id>/review` 同时返回已有评测。`PUT /api/lectures/<lecture_id>/evaluation` 保存原稿的可用性、问题、学情备注和教师修改用时，可关联修订版。
- 接口由 `server/app.py` 注册，`server/lecture/reviews.py` 写入 `server/schema.sql` 定义的 `lecture_evaluations`。每份讲义有一条可更新的评测，随讲义删除。`GET /api/lecture-evaluations/export` 导出评测和生成参数摘要的 JSON。
