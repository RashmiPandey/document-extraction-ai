# 180Medical Backend — Testing & Coverage Guide (Team Document)

**Project:** 180Medical Backend (`Backend/180Medical`)  
**Framework:** [pytest](https://docs.pytest.org/) + [pytest-cov](https://pytest-cov.readthedocs.io/)  
**Last updated:** May 2026  
**Current status:** **227 tests passing** | **≥ 90% coverage** on defined scope

---

## Table of contents

1. [Overview](#1-overview)
2. [One-time setup](#2-one-time-setup)
3. [Test suite structure](#3-test-suite-structure)
4. [What is tested & coverage scope](#4-what-is-tested--coverage-scope)
5. [Running tests](#5-running-tests)
6. [Viewing results (terminal)](#6-viewing-results-terminal)
7. [Coverage dashboard (HTML report)](#7-coverage-dashboard-html-report)
8. [Consolidated report generation](#8-consolidated-report-generation)
9. [CI / pipeline integration](#9-ci--pipeline-integration)
10. [Adding new tests](#10-adding-new-tests)
11. [Troubleshooting](#11-troubleshooting)
12. [Quick reference cheat sheet](#12-quick-reference-cheat-sheet)

---

## 1. Overview

The backend uses **automated unit and API tests** to validate business logic, schemas, security, and auth endpoints **without** requiring a live database, Celery, or GPU/OCR services for every run.

| Goal | How we achieve it |
|------|-------------------|
| Fast feedback | Most tests run in seconds |
| Quality gate | Build fails if coverage &lt; **90%** (scoped modules) |
| Readable reports | HTML coverage dashboard + JUnit XML for CI |
| Safe CI | Test env vars set in `tests/conftest.py` (no production secrets) |

**Key files**

| File | Purpose |
|------|---------|
| `tests/` | All test cases |
| `tests/conftest.py` | Shared fixtures & test environment |
| `pytest.ini` | Pytest configuration & markers |
| `.coveragerc` | Coverage scope & 90% threshold |
| `requirements-dev.txt` | Test dependencies |
| `scripts/run_tests.sh` | One command → all reports |
| `docs/TESTING.md` | Short technical reference |

---

## 2. One-time setup

### Prerequisites

- Python **3.11+** (project uses 3.12 in dev)
- Git clone of the repo
- Terminal access to `Backend/180Medical`

### Install

```bash
cd Backend/180Medical

# Create and activate virtual environment
python3 -m venv venv
source venv/bin/activate          # Linux / macOS
# venv\Scripts\activate           # Windows

# Install production + test dependencies
pip install -r requirements-dev.txt
```

### Verify installation

```bash
pytest --version
# Expected: pytest 8.x or 9.x
```

---

## 3. Test suite structure

```
Backend/180Medical/
├── tests/
│   ├── conftest.py                 # Env vars, HTTP client, DB mocks
│   ├── unit/                       # Fast, isolated logic tests
│   │   ├── test_validators.py      # Password rules
│   │   ├── test_security.py        # JWT, password hashing
│   │   ├── test_schemas.py         # Pydantic v1 schemas
│   │   ├── test_schemas_v2.py      # Pydantic v2 transaction schemas
│   │   ├── test_output_restructure.py
│   │   ├── test_template_*.py      # Template parsing & expansion
│   │   ├── test_email_service.py
│   │   ├── test_ocr_*.py           # OCR validation & factory
│   │   ├── test_llm_factory.py
│   │   ├── test_prompts_registry.py
│   │   └── ... (more unit modules)
│   └── api/                        # HTTP tests (FastAPI TestClient)
│       ├── test_health.py          # /, /health, legacy redirects
│       ├── test_auth.py            # Signup, login, refresh, reset
│       ├── test_deps.py            # API dependencies
│       └── test_exception_handlers.py
├── pytest.ini
├── .coveragerc
└── scripts/run_tests.sh
```

### Test categories (markers)

| Marker | Command | Description |
|--------|---------|-------------|
| `unit` | `pytest -m unit` | Pure Python logic, no HTTP |
| `api` | `pytest -m api` | HTTP endpoints via TestClient |
| `integration` | `pytest -m integration` | Reserved for future DB/E2E tests |

---

## 4. What is tested & coverage scope

### Coverage policy

- **Minimum required:** **90%** line coverage (enforced by `./scripts/run_tests.sh` and `--cov-fail-under=90`).
- **Current:** ~**92%** on the scoped codebase (~1,260 lines measured).
- Configuration: `.coveragerc`

### Included in the 90% gate ✅

| Area | Examples |
|------|----------|
| **Utilities** | Validators, JSON parsing, text normalization, template selection/processor, output restructure, colors, file helpers |
| **Schemas** | Auth, user, transaction, file, audit, template, v2 status/transaction |
| **Core** | Security (JWT), custom exceptions |
| **Prompts** | Registry & base (not large version string files) |
| **Services** | All `app/services/*` modules (email, OCR, LLM, AIDA, Authentik, highlight, observability utils, etc.) — see `tests/unit/services/` |
| **API** | `auth` endpoints (signup, login, refresh, password reset) |

### Excluded from the gate (integration / E2E elsewhere) ⚠️

These are **not** counted toward 90% because they need live infrastructure:

- Upload & template **routes** (`app/routes/*`)
- **Celery** tasks (`file_processing`, `highlight_task`, etc.)
- **LangGraph** agents
- **Live OCR/LLM** (Paddle, Llama, highlight services)
- Large API modules: audit, file, status, transactions, user, Authentik
- Static prompt blobs under `app/prompts/versions/*`

To measure **entire** `app/` (informational only):

```bash
pytest --cov=app --cov-report=term-missing
```

---

## 5. Running tests

### Standard run (recommended for daily dev)

```bash
cd Backend/180Medical
source venv/bin/activate
pytest
```

**Expected output:**

```text
168 passed in ~8s
```

### Run with coverage check (same as CI gate)

```bash
pytest --cov --cov-config=.coveragerc --cov-fail-under=90
```

### Run subsets

```bash
pytest -m unit              # Unit tests only
pytest -m api               # API tests only
pytest tests/unit           # All files under tests/unit/
pytest tests/api/test_auth.py -v   # Single file, verbose
```

### Stop on first failure

```bash
pytest -x
```

### Run one specific test

```bash
pytest tests/unit/test_security.py::TestJwtTokens::test_create_and_decode_access_token -v
```

---

## 6. Viewing results (terminal)

After `pytest` finishes, the terminal shows:

```text
======================== 168 passed in 7.62s ========================
```

### If tests fail

- **Red `FAILED`** lines show which test broke.
- Use **`-v`** for full test names.
- Use **`--tb=long`** for full stack traces:

```bash
pytest tests/api/test_auth.py -v --tb=long
```

### Coverage summary in terminal

When running with coverage:

```bash
pytest --cov --cov-config=.coveragerc --cov-report=term-missing
```

You will see a table like:

```text
Name                              Stmts   Miss  Cover   Missing
---------------------------------------------------------------
app/utils/validators.py              18      0   100%
app/core/security.py                 ...    ...   ...
---------------------------------------------------------------
TOTAL                              1260     94  92.5%
```

- **Stmts** — executable lines  
- **Miss** — lines not run by any test  
- **Missing** — line numbers still uncovered  

---

## 7. Coverage dashboard (HTML report)

The **HTML coverage dashboard** is the main visual report for the team. It shows file-by-file coverage with green/red highlighting.

### Generate the dashboard

```bash
./scripts/run_tests.sh
```

Or manually:

```bash
mkdir -p reports
pytest --cov --cov-config=.coveragerc \
  --cov-report=html:reports/coverage \
  --cov-report=term-missing
```

### Open the dashboard

| OS | Command |
|----|---------|
| **Linux** | `xdg-open reports/coverage/index.html` |
| **macOS** | `open reports/coverage/index.html` |
| **Windows** | `start reports\coverage\index.html` |

Or open in your IDE: navigate to  
`Backend/180Medical/reports/coverage/index.html` → open in browser.

### How to read the dashboard

1. **Index page** — Overall coverage % and list of all modules.
2. **Click a file** — See which lines are:
   - **Green** — executed by at least one test  
   - **Red** — never executed  
   - **Yellow** — partial branch coverage (if branch coverage enabled)  
3. Use this to find gaps before adding new tests.

### Screenshot-style walkthrough

```text
reports/
├── coverage/
│   ├── index.html          ← START HERE (dashboard home)
│   ├── function_index.html
│   └── app_utils_validators_py.html   ← per-file detail pages
├── coverage.xml            ← machine-readable (SonarQube, etc.)
└── junit.xml               ← test results for CI
```

> **Note:** `reports/` is in `.gitignore` — generate locally or in CI; do not commit.

---

## 8. Consolidated report generation

Use **`scripts/run_tests.sh`** to run everything in one step:

```bash
chmod +x scripts/run_tests.sh    # first time only
./scripts/run_tests.sh
```

### What it produces

| Artifact | Path | Use case |
|----------|------|----------|
| **Terminal summary** | stdout | Pass/fail + coverage % |
| **Coverage HTML dashboard** | `reports/coverage/index.html` | Team review, finding gaps |
| **Coverage XML** | `reports/coverage.xml` | SonarQube, Azure DevOps, Codecov |
| **JUnit XML** | `reports/junit.xml` | Jenkins, GitLab, GitHub Actions test tab |
| **HTML test report** (optional) | `reports/report.html` | Per-test pass/fail in browser (needs `pytest-html`) |

### Optional: HTML test report

```bash
pip install pytest-html
./scripts/run_tests.sh
xdg-open reports/report.html
```

### Custom output directory

```bash
REPORT_DIR=/tmp/180medical-reports ./scripts/run_tests.sh
```

### Pass extra arguments to pytest

```bash
./scripts/run_tests.sh -m unit -x    # unit only, stop on first fail
./scripts/run_tests.sh -v              # verbose
```

---

## 9. CI / pipeline integration

### Example GitHub Actions job

```yaml
name: Backend Tests

on: [push, pull_request]

jobs:
  test:
    runs-on: ubuntu-latest
    defaults:
      run:
        working-directory: Backend/180Medical

    steps:
      - uses: actions/checkout@v4

      - uses: actions/setup-python@v5
        with:
          python-version: "3.12"

      - name: Install dependencies
        run: |
          python -m pip install --upgrade pip
          pip install -r requirements-dev.txt

      - name: Run tests with coverage gate
        run: ./scripts/run_tests.sh

      - name: Upload test reports
        if: always()
        uses: actions/upload-artifact@v4
        with:
          name: backend-test-reports
          path: Backend/180Medical/reports/
```

### Using JUnit XML in CI

- **GitHub Actions:** Use `publish-unit-test-result` action or similar with `reports/junit.xml`.
- **Jenkins:** Publish JUnit plugin → point to `reports/junit.xml`.
- **Azure DevOps:** Publish Test Results → `reports/junit.xml`.

### Using coverage XML

- Import `reports/coverage.xml` into **SonarQube**, **Codecov**, or **Coveralls** for PR comments and trends.

---

## 10. Adding new tests

### Unit test (preferred for pure logic)

1. Create `tests/unit/test_<module_name>.py`
2. Import the function/class under test
3. Mark with `@pytest.mark.unit`
4. Run: `pytest tests/unit/test_<module_name>.py -v`

**Example:**

```python
import pytest
from app.utils.validators import PasswordValidator

@pytest.mark.unit
def test_password_requires_uppercase():
    ok, errors = PasswordValidator.validate("lowercase1!")
    assert ok is False
    assert any("uppercase" in e for e in errors)
```

### API test (HTTP endpoints)

1. Add to `tests/api/` or extend `tests/api/test_auth.py`
2. Use `client` or `client_with_db` fixture from `conftest.py`
3. Mock DB with `AsyncMock` on `session.scalar`, etc.
4. Mark with `@pytest.mark.api`

**Example:**

```python
@pytest.mark.api
def test_health(client):
    response = client.get("/health")
    assert response.status_code == 200
    assert response.json()["status"] == "healthy"
```

### After adding tests

```bash
pytest --cov --cov-config=.coveragerc --cov-fail-under=90
./scripts/run_tests.sh
```

Open `reports/coverage/index.html` and confirm your new code is green.

### Checklist for new features

- [ ] Unit tests for new utility/schema logic  
- [ ] API tests for new public endpoints (with mocked DB)  
- [ ] Coverage stays ≥ 90% on scoped modules  
- [ ] No unawaited coroutines in tests (mock `asyncio.create_task` for background emails)  
- [ ] `168+` tests still pass with zero warnings  

---

## 11. Troubleshooting

| Issue | Solution |
|-------|----------|
| `ModuleNotFoundError: No module named 'app'` | Run from `Backend/180Medical`; `pytest.ini` sets `pythonpath = .` |
| `SECRET_KEY` / env errors | Tests set defaults in `tests/conftest.py`; do not rely on production `.env` |
| Coverage below 90% | Open HTML report → find red files → add tests or discuss omit scope in `.coveragerc` |
| `coroutine was never awaited` warning | Mock `asyncio.create_task` and close coroutines (see `tests/api/test_auth.py`) |
| Langfuse/network errors in logs | Expected in sandbox; tests still pass. `LANGFUSE_*` cleared in conftest |
| `pytest-html` not found | Optional; install with `pip install pytest-html` or ignore HTML test report |
| Database connection errors | Unit/API tests should **not** need PostgreSQL; check for missing mocks |

---

## 12. Quick reference cheat sheet

```bash
# Setup (once)
cd Backend/180Medical && python3 -m venv venv && source venv/bin/activate
pip install -r requirements-dev.txt

# Daily: run all tests
pytest

# CI-equivalent: tests + 90% coverage gate + reports
./scripts/run_tests.sh

# Open coverage dashboard
xdg-open reports/coverage/index.html    # Linux

# Unit only / API only
pytest -m unit
pytest -m api

# One file, verbose
pytest tests/api/test_auth.py -v

# Full repo coverage (informational, not gated)
pytest --cov=app --cov-report=term-missing
```

---

## Contact & ownership

- **Test configuration:** `pytest.ini`, `.coveragerc`, `tests/conftest.py`
- **Report script:** `scripts/run_tests.sh`
- **Questions:** Backend team / whoever owns the `test_case_1` or `test_cases` branch

---

*This document is intended for sharing with the full development team. For a shorter technical reference, see `docs/TESTING.md`.*
