# Zhiye · Personalized Lecture, Quiz and Grading Assistant for Teachers

知页 generates teacher-facing lecture notes from course materials, student profiles and the lesson's goal, builds matching quizzes and classroom slides, grades student work, and records the results in student profiles. It runs on one computer, as a desktop app or a local web service.

> A prototype. Everything the model produces must be reviewed by a teacher before use. Real-model testing has been small, and no independent teacher has evaluated the results.

## Features

| Page | What it does |
| --- | --- |
| 首页 Home | Next step, lesson workflow and recent lectures |
| 备课 Lessons | Plan a lesson (up to 60 knowledge points) and generate lectures for a class or individual students, with matching exercises and editable PPTX slides |
| 出题 Quizzes | Exercises by level, difficulty and type; every answer is checked against a blind re-solve |
| 阅卷 Grading | Suggested scores for uploaded answers (images, PDF, Word); confirmed results go into student profiles |
| 课程 Courses | Course materials (text, Markdown, PDF, Word, PowerPoint, images) and a knowledge library recognized from them |
| 班级 Classes | Rosters, class profiles and learning evidence |
| 记录 Records | Lecture, quiz and grading history |
| 设置 Settings | Models, agents, appearance, data backup |

The model never changes a student profile or the knowledge library: a teacher confirms every change. Five agents (grading re-check, learner-based retrieval, answer check, knowledge-point gap check, duplicate check) can each be switched off.

## Install

Download the installer from [Releases](../../releases): `.exe` for Windows; `.deb`, `.AppImage` or `.tar.gz` for Linux. Data is kept in `%LOCALAPPDATA%\Zhiye` or `~/.local/share/zhiye` and survives upgrades. Usage: [user guide](docs/user-guide.md) (Chinese).

## Run from source

Requirements: Python 3.12+, PostgreSQL 13+, an OpenAI-compatible model service; Node.js 22+ for the desktop client and the frontend tests.

```bash
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
cp .env.example .env    # fill in the model keys and DATABASE_URL
./tools/dev.sh          # http://127.0.0.1:5055
```

On Windows:

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
Copy-Item .env.example .env
.\.venv\Scripts\python.exe -X utf8 server\init_db.py
.\.venv\Scripts\python.exe -X utf8 server\app.py
```

The database must be named `lecture_demo_prototype`.

Desktop client: `cd desktop && npm install && npm run dev`. Installers are built by [desktop.yml](.github/workflows/desktop.yml) when a tag `vX.Y.Z` is pushed.

## Tests

```bash
.venv/bin/python -m unittest discover -s server/tests
cd desktop && npm test
```

Tests never call a real model. CI also runs `ruff check server tools`.

## Layout

```text
server/       Flask API and web page
desktop/      Electron client and installers
tools/        Dev script, icon builder, slide layout engine
assets/       Slide templates
docs/         User guide (Chinese)
```

## License

[MIT](LICENSE) for the project's own code and documentation. Third-party material keeps its own terms:

| Material | Where | Terms |
| --- | --- | --- |
| KaTeX 0.16.11 | `server/static/vendor/katex/` | MIT |
| Lucide 0.469.0 icons | `server/static/vendor/lucide/` | ISC, with portions from Feather under MIT |
| AutoAnimate 0.10.2 | `server/static/vendor/auto-animate/` | MIT |
| Slide templates | `assets/ppt-templates/` | CC0 and MIT, see `assets/ppt-templates/licenses/` |
| Bundled in the installers | PostgreSQL 17, CPython 3.12, Electron with Chromium, the packages in `requirements.txt` | Each under its own license (psycopg is LGPL-3.0); the texts ship in the packages |
