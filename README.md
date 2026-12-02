# Zhiye · Personalized Lecture, Quiz and Grading Assistant for Teachers

知页 generates teacher-facing lecture notes from **course materials**, **student profiles** and **the requirements of the lesson**, then builds matching quizzes, classroom slides and a lesson package from the same lecture, grades student work, and records the results back into the student profile. It runs on one computer, as a desktop app or a local web service.

> A prototype. Lectures, questions, slides and scores are model-generated: the program checks structure, length, arithmetic and citation IDs only, so a teacher must review everything before use.

## Features

| Page | What it does |
| --- | --- |
| 首页 Home | See the next step, the lesson preparation workflow and recent lectures |
| 备课 Lessons | Plan a lesson (knowledge points, audience, goal), then generate its lectures on the same page for a whole class or individual students; run class batches, revise individual sections, compare and export. The 配套练习 (Matching exercises) and 授课课件 (Classroom slides) tabs provide matching quizzes, editable PPTX slides and lesson packages |
| 出题 Quizzes | Exercises by course, level, difficulty and type; student and teacher versions. Every answer is checked against a blind re-solve, and an agent corrects, rewrites or flags the ones that disagree |
| 阅卷 Grading | Upload answers (images, PDF, Word), get suggested scores, confirm evidence into student profiles. An agent re-checks doubtful questions and hands the ones it cannot settle to the teacher |
| 课程 Courses | Course resources and a knowledge library recognized from uploads and confirmed by the teacher |
| 班级 Classes | Rosters with CSV import, class profiles, each student's record and learning evidence |
| 记录 Records | Lecture, quiz and grading records, including lecture generation history and background jobs |
| 设置 Settings | Appearance, model configuration, service checks and agent switches |

How it behaves:

- Every model request is saved with its SHA-256 before it is sent, and history does not change when materials or profiles change later.
- The model never edits a student profile; a teacher confirms every change.
- The three agents (grading re-check, learner-based retrieval, answer check) only run read-only queries and never write a profile. Each can be switched off, and without tool calls the steps run as before.
- Images are read by a separate vision model; the language model receives only the text.

## Install the desktop app

Download the installer for your system from [Releases](../../releases): `.exe` for Windows; `.deb`, `.AppImage` or `.tar.gz` for Linux. It bundles PostgreSQL and Python, starts with an empty workspace and keeps data in `%LOCALAPPDATA%\Zhiye` or `~/.local/share/zhiye`. The installers are not code-signed and do not update themselves.

Setting up a model and daily use: [user guide](docs/user-guide.md) (Chinese).

## Quick Start (from source)

Requirements: Python 3.12+, PostgreSQL 13+, and an OpenAI-compatible model service (for example [Alibaba Cloud Model Studio](https://help.aliyun.com/zh/model-studio/first-api-call-to-qwen)). Node.js 22+ for the desktop client and the frontend tests.

```bash
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
cp .env.example .env    # then fill in the model keys and DATABASE_URL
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

- All settings are in `.env`; [.env.example](.env.example) explains each one.
- The database must be named `lecture_demo_prototype`. It is created on first start if your account may create databases; otherwise run `sudo -u postgres createdb --owner="$USER" lecture_demo_prototype` once.
- A source checkout starts with demonstration courses and fictional students.

## Desktop client development

```bash
cd desktop
npm install
npm run dev     # the client running the code in this repository, with its own data folder
npm test
```

To build an installer for the current system: `node scripts/stage.mjs`, `node scripts/smoke.mjs --resources build/resources`, `node scripts/dist.mjs`. To release, push a tag `vX.Y.Z` that matches `desktop/package.json`; [desktop.yml](.github/workflows/desktop.yml) drafts a GitHub Release, which is published by hand.

## Tests

```bash
.venv/bin/python -m unittest discover -s server/tests
```

Tests use a temporary schema in the dedicated database and never call a real model. CI ([tests.yml](.github/workflows/tests.yml)) also runs `ruff check server tools`. Test code is left out of the installers.

## Layout

```text
server/       Flask API and web page: lecture/ slides/ quiz/ course/ retrieval/ llm/ render/ agents/, prompts/, static/, tests/
desktop/      Electron client and installers
tools/        dev.sh, icon builder, ppt-kit/ (slide layout engine)
assets/       Slide templates
docs/         User guide, design and developer notes
```

What a run writes (uploads, grading records) goes to `.runtime/`, which is not committed.

## Documentation (Chinese)

| Document | Contents |
| --- | --- |
| [docs/user-guide.md](docs/user-guide.md) | Teacher's guide |
| [docs/design.md](docs/design.md) | Top-level design and the reasons for the key decisions |
| [docs/project_map.md](docs/project_map.md) | Modules, data flow and storage, for developers |

## Status

The features above are implemented and covered by automated tests. Real-model testing has been small, and no lecture has been scored by an independent teacher, so nothing is claimed about saved preparation time or learning gains. Lectures and quizzes still contain occasional math errors. The three agents were compared on and off only on small synthetic sets. Measurements and open problems: [docs/design.md](docs/design.md).

## License

The project's own code and documentation, including the slide layout engine in `tools/ppt-kit/`, are released under the [MIT License](LICENSE), as is. Third-party material keeps its own terms:

| Material | Where | Terms |
| --- | --- | --- |
| KaTeX 0.16.11 | `server/static/vendor/katex/` | MIT |
| Lucide 0.469.0 icons | `server/static/vendor/lucide/` | ISC, with portions from Feather under MIT |
| AutoAnimate 0.10.2 | `server/static/vendor/auto-animate/` | MIT |
| Slide templates | `assets/ppt-templates/` | CC0 and MIT, see `assets/ppt-templates/licenses/` |
| Bundled in the installers | PostgreSQL 17, CPython 3.12, Electron with Chromium, the packages in `requirements.txt` | Each under its own license (psycopg is LGPL-3.0); the texts ship in the packages |
