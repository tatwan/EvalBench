# EvalBench

![EvalBench: find out which local model to use. A map of accuracy against speed, with the pick in yellow](images/evalbench-2-banner.png)

**Find out which local model to use.** EvalBench gives your Ollama models the same questions, checks every answer, and names the one that fits your machine.

[![Ollama-first](https://img.shields.io/badge/Ollama-first-111827)](./README.md)
[![Local-first Privacy](https://img.shields.io/badge/Local--first-privacy%20friendly-16a34a)](./README.md)
[![LLM-as-Judge Optional](https://img.shields.io/badge/LLM--as--Judge-optional-0ea5e9)](./README.md)
[![Custom Datasets](https://img.shields.io/badge/Datasets-custom%20builder-f59e0b)](./README.md)
[![Blind vote](https://img.shields.io/badge/Blind%20vote-ELO%20ranking-ef4444)](./README.md)
[![Export](https://img.shields.io/badge/Export-JSON%20%7C%20Markdown%20%7C%20CSV-8b5cf6)](./README.md)
[![Frontier Compare](https://img.shields.io/badge/Compare-OpenAI%20%7C%20Gemini%20%7C%20Claude%20%7C%20Grok%20%7C%20OpenRouter-2563eb)](./README.md)
[![License](https://img.shields.io/badge/License-MIT-black)](./README.md)

**Status**: v2.0.1 - names a pick for each task, with every answer to back it up; checks answers by rule, never by a judge; works without the internet.

![A run from start to pick: six models answer in turn, each right answer lifts a dot, and EvalBench names one](images/evalbench-2-run.gif)

*Speeded up. The models and answers are invented.*

---

## Table of Contents

- [Why EvalBench](#why-evalbench)
- [Why It's Different](#why-its-different)
- [Quickstart (60 Seconds)](#quickstart-60-seconds)
- [Real Usage Example](#real-usage-example)
- [Screenshots](#screenshots)
- [Architecture](#architecture)
- [Core Concepts](#core-concepts)
- [Features](#features)
- [Try in 5 Minutes](#try-in-5-minutes)
- [Public Status](#public-status)
- [Releases](#releases)
- [Technical Stack](#technical-stack)
- [Setup & Installation](#setup--installation)
- [Platform Notes](#platform-notes)
- [How to Run and Stop](#how-to-run-and-stop)
- [Validation](#validation)
- [Roadmap](#roadmap)
- [Contributing](#contributing)

---

## Why EvalBench

EvalBench is for builders who run local models and want evidence, not vibes.

It gives you one practical loop:
1. **Choose a task and set your bar**, before you see any result.
2. **Watch the models answer**, one at a time, so their speeds are fair.
3. **Read the verdict**: one sentence that names your pick, or says honestly that there is none.
4. **Open any answer** to see why it was right or wrong, and correct it if the rule was wrong.
5. **Use your own questions**, so the result is about your work and not about a benchmark.

This project started as a teaching tool for students to learn golden datasets, metrics, and LLM-as-Judge without writing heavy pipeline code.

If you want "LM Studio for evaluation" with stronger rigor and dataset control, this is it.

## Why It's Different

- **Local-first by design**: EvalBench is intentionally single-user and local-first, with SQLite on-device and encrypted key storage.
- **Cloud models are a yardstick**: add OpenAI, Gemini, Claude, Grok or Groq models to a run if you like, or hundreds more with one OpenRouter key. The lists come from each company, newest first where it gives dates. They are never the pick.
- **Objective + subjective scoring in one flow**: combine reference metrics with optional LLM-as-Judge scoring and rationale.
- **Dataset creation is a core feature**: build, import, copy, and safely manage custom datasets from inside the product.
- **Two modes of truth**: checked answers, and your own taste in blind votes with an Elo ranking. They are never mixed.
- **Made for learning too**: the guide says what each score means and when not to trust it.

## Quickstart (60 Seconds)

1. Start Ollama locally and ensure at least one model is pulled.
2. Install dependencies and start EvalBench:

```bash
npm install
npm run dev
```

3. Open http://localhost:5173.
4. Choose **Start your first run**. Ten math questions are included.

## Real Usage Example

Which of two local models is better at math word problems?

1. Open **New run** and choose Math. Every model on your computer that writes answers is chosen already.
2. Set your bar, for example 7 of 10 right.
3. Start the run. Each right answer lifts a model's dot on the map.
4. Read the verdict, such as "Pick llama3.2:3b. It matches a model over three times its size."
5. Choose the biggest model your computer can run, and the pick follows.
6. If an answer is unclear and could change the pick, EvalBench asks you.
7. Save the run as CSV, Markdown or JSON.

## Screenshots

The models and answers in these pictures are invented.

### The verdict, with every answer behind it
![A verdict that names a pick, a map of accuracy against speed, and a grid of every answer](images/evalbench-2-verdict.png)

### A run that is going
![A run in progress: 34 of 60 answers are in](images/evalbench-2-running.png)

### Setting up a run
![New run: the task, the questions, the models and the bar](images/evalbench-2-new-run.png)

## Architecture

EvalBench uses a **local-first** architecture optimized for privacy and speed. It separates a lightweight, reactive frontend from a heavy, computational Python backend.

```
┌─────────────────────────────────────────────────────────────┐
│                    Frontend (React + Vite)                  │
│  ┌──────────────┬──────────────┬──────────────┬──────────┐  │
│  │  Home        │ New run      │  Verdict     │Blind vote│  │
│  └──────────────┴──────────────┴──────────────┴──────────┘  │
└─────────────────────────────────────────────────────────────┘
                             ↕ REST API + Server-Sent Events (SSE)
┌─────────────────────────────────────────────────────────────┐
│            Backend (Python FastAPI)                         │
│  ┌──────────────┬──────────────┬──────────────┐             │
│  │  Scoring     │ Eval Runner  │  Ollama      │             │
│  │  Algorithms  │              │  Integration │             │
│  └──────────────┴──────────────┴──────────────┘             │
└─────────────────────────────────────────────────────────────┘
                             ↕
               SQLite Database (evalbench.db)
```

## Core Concepts

### 1. Right, Wrong or Unclear
For tasks with a correct answer (math, multiple choice, classification, short facts, answers from a document, code and embeddings), EvalBench decides each answer by rule:
- It reads the final number, the chosen option or the expected words, not the whole response.
- When the text does not settle it, the answer is **unclear**. Unclear is never counted as wrong.
- An answer that ran out of room counts as wrong and says so. A model that failed to answer has no score.

Every model, local or cloud, gets the same prompt, temperature (0), seed and answer length, one model at a time. If a provider refuses a setting, the run records it. The verdict endpoint, `GET /api/eval-runs/{id}/verdict`, compares the two best local models question by question with an exact sign test.

**Model-written code only runs in a sandbox**: the one built into macOS, or Docker with a Python image already on your machine. It has no network, cannot write files or start programs, and has time and memory limits. Without a sandbox, code questions are switched off.

### 2. Traditional Reference Metrics
We use established Python libraries (`rouge-score`, `sacrebleu`, `nltk`) to compute metrics like ROUGE, BLEU, Token F1, and Distinct-1/2 locally against Ground-Truth Golden Datasets. Datasets are seeded from inline subsets at startup (no external downloads).

### 3. LLM-as-Judge (Optional)
For subjective generation tasks, EvalBench can optionally use a configured judge model to score outputs on criteria such as coherence, fluency, and relevance. Judge providers are loaded lazily so optional SDKs do not block the core app, and judge scoring can be turned off entirely from Settings when you want objective-only runs. A judge never decides whether an answer is right. A judge that fails, or gives no readable score, counts as "could not check", not as zero.

### 4. How Sure A Pick Is
The two best local models are compared on the questions where they disagree, with an exact paired test. Only a gap that would happen by chance less than 5 times in 100 is called clear. Otherwise the verdict says "but only just", or lets the smaller model win a tie. A model that stopped early has no score, and tasks are never averaged together.

---

## Features

- **A pick for each task**: Home shows which model to use for what, and what to do next where there is no pick.
- **The climb**: a run shows each answer as it comes in. Refresh the page or open it twice, and nothing is lost.
- **Size choice**: say how big a model your computer can run, and the pick changes with it.
- **Every answer opens**: the question, what was expected, the model's own words, and why it was scored that way.
- **You have the last word**: correct any answer, and undo it.
- **Try it again**: a stopped or failed run asks only what is missing.
- **11 tasks**: math, knowledge, short facts, answers from documents, labels, code, truthfulness, finding text, summaries, translation and chat. The last three have no right or wrong, so they show scores and no pick.
- **Your own questions**: write them, paste them, or import CSV or JSON. A bad row is named. Used sets cannot be deleted.
- **Side by side**: two models from one run or two, if the questions and settings match.
- **Blind vote**: choose the better of two answers before you see who wrote them, with a ranking.
- **Optional judge**: a model can score how answers are written, from 1 to 5, and say why beside each answer. A cloud judge is tried before a run starts, and it can score saved answers later. It never decides right or wrong.
- **Light and dark**, by keyboard, with reduced motion, and on a phone.
- **Works without the internet**. A few extra scores use small language models that are downloaded once, the first time they are needed. The one for summaries is more than 1 GB, and New run says so.

---

## Try in 5 Minutes

1. Pull two models that write answers, for example `ollama pull qwen3:1.7b` and `ollama pull smollm2:360m`.
2. Open **New run**, choose Math and start.
3. Open a wrong answer from the grid and read what the model said.
4. Open **Datasets**, choose Add your own, write six questions from your own work, and run them.
5. Open **Blind vote** and vote on two answers.

---

## Public Status

- Version: v2.0.1
- Canonical changelog: [GitHub Releases](https://github.com/tatwan/EvalBench/releases)
- Validation baseline: `npm run check`, `pytest -q` and `npx playwright test`

## Releases

GitHub Releases are the canonical changelog for EvalBench and include shipped features, user impact, validation evidence, and upgrade notes.

- [View Releases](https://github.com/tatwan/EvalBench/releases)

### Upgrading to v2.0.0

Earlier versions scored many answers wrongly. The first start after upgrading fixes past runs once:
- `evalbench.db` is first copied to `evalbench.backup-<date>.db` beside it. If that fails, nothing is changed and the app does not start.
- Math, code, knowledge, classification and QA runs are scored again from their saved answers.
- RAG runs, truthfulness runs with open questions, and summary runs are marked "Not reliable". The models had never seen the documents, or were never asked to summarise.
- Old runs stay readable, but give no pick, because no bar was set before them.
- Nothing is deleted.

Old addresses lead to the new pages:

| Before | Now |
|---|---|
| `/evaluate` | `/new` |
| `/evaluate/7` | `/runs/7` |
| `/history` | `/runs` |
| `/learn` | `/guide` |
| `/leaderboard` | `/arena/leaderboard` |

Two routes are gone: `/api/eval-results`, and `/results` and `/stats` of a run. Use `/api/eval-runs/{id}/sheet`, `/verdict` or `/export`.

### Release Quality Checklist (recommended)

- Scope summary: **What shipped** and user impact: **Why it matters**
- Explicit upgrade notes: breaking changes, migration steps, config/env changes
- Validation evidence: `npm run check`, `pytest -q`, plus commit/tag reference

---

## Technical Stack

| Layer | Technology |
|-------|-----------|
| **Frontend UI** | React 18, Vite, TypeScript, plain CSS |
| **Routing & State** | Wouter, TanStack React Query |
| **Backend Framework** | Python 3, FastAPI |
| **Database** | SQLite (via SQLAlchemy ORM) |
| **Validation** | Pydantic v2 |
| **Scoring Libs** | `rouge-score`, `sacrebleu`, `nltk`, `scipy` |

---

## Setup & Installation

### Prerequisites
1. **Node.js**: v20.19 or higher (for the frontend React app)
2. **Python**: v3.11 or higher (Windows users: Python 3.12 is recommended for best dependency compatibility)
3. **Ollama**: Installed locally and running on `http://localhost:11434` (with at least one model pulled)
4. **uv**: Required for backend install/run, but you can install it with `pip` if it is missing

### Installation Steps

1. **Clone and Install Frontend**
```bash
git clone https://github.com/tatwan/EvalBench.git
cd EvalBench
npm install
```

2. **Install Backend Dependencies**
EvalBench uses `pyproject.toml` dependency management (lockfile: `uv.lock`) as the source of truth.

If you want to install Python deps explicitly up front, run:
```bash
uv sync
```

If you do not have `uv`, install it first with pip:
```bash
python -m pip install uv
```

Then rerun:
```bash
uv sync
```

Or use the npm helper:
```bash
npm run py:install
```

## Platform Notes

macOS is the primary development environment. The notes below are for Windows users.

### Python Version On Windows
Project metadata currently allows Python 3.11+ (see `pyproject.toml`), but plain `uv sync` on Windows may select a very new interpreter (for example 3.14) and fail due to binary dependency and toolchain gaps.

Use Python 3.12 explicitly for reliable setup:

```bash
uv sync --python 3.12
```

### PowerShell Execution Policy
If npm commands fail with a "running scripts is disabled" error, run:

```powershell
Set-ExecutionPolicy -ExecutionPolicy RemoteSigned -Scope CurrentUser
```

### npm run dev On Windows
If combined startup fails in your shell, run frontend and backend separately:

```powershell
# Terminal 1
npm run dev:frontend

# Terminal 2
npm run dev:backend
```

If combined startup works in your environment, you can keep using `npm run dev`.

### Security Note — Encryption Key Backup

**Save and check** in **Settings** asks the company whether a key works, and which models it can use. That is free. It cannot see whether the account has credit; **Test the judge** can, with one tiny real request that is paid for. Lists of models are read again by themselves after 12 hours, and the last one stays for when you are offline.

A cloud model is always kept with its company. A model without one is asked through Ollama only, whatever its name. With OpenRouter, only companies that do not keep your questions are used, unless you change that.

On first run, EvalBench auto-generates an encryption key at `~/.evalbench_key` (chmod 600). All API keys entered in Settings are encrypted with this key before being stored in `evalbench.db`.

**Back up `~/.evalbench_key`.** If you lose this file, stored API keys become permanently unreadable and must be re-entered.

> This app is designed for single-user local use. Do not expose the backend port over a network.

---

## How to Run and Stop

### 🟢 Starting the App

You can start the entire stack (both the Vite Frontend and the FastAPI Backend) with a **single command** from the root `EvalBench` directory:

```bash
npm run dev
```

This command uses `concurrently` to spin up two processes:
- **Frontend** runs on `http://localhost:5173`
- **Backend** runs on `http://localhost:8001` (Note: The frontend automatically proxies `/api` requests to this port).

Open `http://localhost:5173` in your browser to view EvalBench.

### 🔴 Stopping the App
To stop the application, simply go to the terminal window where it is currently running and press:

**`Ctrl + C`**

This will gracefully terminate both the Frontend Vite server and the Backend FastAPI server simultaneously. Make sure to close the browser tab to avoid any lingering connection attempts.

---

## Validation

Use these commands before shipping changes:

```bash
npm run check
pytest -q
npx playwright test
```

The browser tests use a temporary database, invented models and a stand-in for Ollama. They need Playwright's Chromium: `npx playwright install chromium`.

Release notes in GitHub Releases are the canonical changelog for this project.

---

## Roadmap

- Broader provider and model coverage for evaluated comparison baselines
- Additional benchmark packs and deeper task-specific metrics
- Richer shareable reporting and export workflows
- Better handling of larger runs
- Stronger dataset provenance, governance, and collaboration workflows

---

## Contributing

Ideas, issues, and PRs are welcome. Here are the most impactful ways to contribute:

### Adding a New Task Type
1. Add the name to `TaskType` in `backend/schemas.py` and to `Task` in `client/src/lib/api.ts`.
2. Say how an answer is decided in `backend/scoring/answer_check.py`, or add the task to `NO_RIGHT_OR_WRONG` in `backend/services/eval_runner.py`.
3. Name its scores in `TASK_METRICS` (`eval_runner.py`) and which of them are shown in `SCORES_SHOWN` (`backend/services/task_info.py`).
4. Add questions in `backend/services/dataset_seeder.py`, and the plain words in `client/src/lib/tasks.ts`.
5. Add tests in `tests/`.

### Adding a New Score
1. Put the calculation in `backend/scoring/` and call it from `_extra_scores` in `eval_runner.py`.
2. Give it a plain name in `SCORE_WORDS` and show it in `SCORES_SHOWN` (`task_info.py`).
3. Say how to read it, and when it misleads, in `client/src/pages/Learn.tsx`. A test fails if you forget.

### Adding a New Dataset
When proposing a new built-in dataset, please include:
- The benchmark source + license
- Expected metric behavior on known-good outputs
- A small seed subset (10–20 examples) for quick local tests

### General Guidelines
- Open an issue before large PRs to align on scope.
- Keep PRs focused — one feature or fix per PR.
- Run `npm run check`, `pytest -q` and `npx playwright test` before submitting and include the output in your PR description.

---

## License
MIT
