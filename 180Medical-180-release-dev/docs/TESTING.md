# Backend testing guide

> **Team shareable doc:** See **[BACKEND_TESTING_TEAM_GUIDE.md](./BACKEND_TESTING_TEAM_GUIDE.md)** for full documentation (setup, reports, coverage dashboard, CI, troubleshooting).

## Coverage target (90%+)

CI and `./scripts/run_tests.sh` enforce **≥ 90% line coverage** on the scope defined in `.coveragerc`:

| Included | Excluded (integration / E2E) |
|----------|------------------------------|
| `app/utils` (except file_converter, template_loader, transaction_status, audit_utils, template_db) | Routes, Celery tasks, LangGraph agents |
| `app/schemas`, `app/prompts` (registry/base; not version string blobs) | Live OCR/LLM/highlight/AIDA services |
| `app/core` security & exceptions | `app/db`, large API modules |
| `app/api/v1/endpoints/auth.py` | Prompt version files under `prompts/versions/` |

Full-repo coverage (all of `app/`):

```bash
pytest --cov=app --cov-report=term-missing
```

## Setup (one time)

```bash
cd Backend/180Medical
python -m venv venv
source venv/bin/activate
pip install -r requirements-dev.txt
```

## 1. Run tests

### Quick run (terminal only)

```bash
pytest
```

### Run by category

```bash
pytest -m unit          # utilities, security, validators (no HTTP)
pytest -m api           # FastAPI TestClient endpoints
pytest tests/unit       # unit tests only
pytest tests/api        # API tests only
```

### Verbose / single file

```bash
pytest -v
pytest tests/unit/test_security.py -v
pytest tests/unit/test_security.py::TestJwtTokens::test_create_and_decode_access_token
```

## 2. View test results

| Output | Location | How to open |
|--------|----------|-------------|
| Pass/fail summary | Terminal | Shown when `pytest` finishes |
| HTML test report (optional) | `reports/report.html` | `pip install pytest-html` then run `scripts/run_tests.sh` |
| JUnit XML (CI tools) | `reports/junit.xml` | Import in Jenkins, GitLab, Azure DevOps, etc. |
| Coverage (terminal) | Terminal | `--cov-report=term-missing` |
| Coverage (HTML) | `reports/coverage/index.html` | Open in browser |

Example after generating reports:

```bash
xdg-open reports/report.html          # Linux
xdg-open reports/coverage/index.html  # Linux
open reports/report.html              # macOS
```

## 3. Consolidated report generation

Use the helper script to run all tests and write every report format in one step:

```bash
chmod +x scripts/run_tests.sh
./scripts/run_tests.sh
```

Custom report directory:

```bash
REPORT_DIR=/tmp/180medical-reports ./scripts/run_tests.sh
```

Pass extra pytest arguments:

```bash
./scripts/run_tests.sh -m unit -x   # stop on first failure, unit only
```

### Manual equivalent (without script)

```bash
mkdir -p reports
pytest \
  --cov=app \
  --cov-report=term-missing \
  --cov-report=html:reports/coverage \
  --cov-report=xml:reports/coverage.xml \
  --junitxml=reports/junit.xml \
  # optional: --html=reports/report.html --self-contained-html  (needs pytest-html)
```

Add `reports/` to `.gitignore` if you do not want local reports committed.

## Test layout

```
tests/
├── conftest.py              # env vars + TestClient fixture
├── unit/                    # pure logic (fast)
│   ├── test_validators.py
│   ├── test_security.py
│   ├── test_json_response.py
│   ├── test_text_utils.py
│   ├── test_common.py
│   ├── test_exceptions.py
│   └── test_transaction_status.py
└── api/                     # HTTP smoke tests
    └── test_health.py
```

## CI suggestion

Add a GitHub Actions job:

```yaml
- run: pip install -r requirements-dev.txt
- run: ./scripts/run_tests.sh
- uses: actions/upload-artifact@v4
  with:
    name: test-reports
    path: reports/
```

## Extending tests

- **Unit tests**: add files under `tests/unit/` for `app/utils/*`, `app/core/*`, pure functions.
- **API tests**: mock DB/services with `pytest-mock` or override FastAPI dependencies in `conftest.py`.
- **Integration tests**: mark with `@pytest.mark.integration` and use a test database; run separately: `pytest -m integration`.
