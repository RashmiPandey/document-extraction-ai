#!/usr/bin/env bash
# Run backend tests and generate consolidated reports under reports/
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

REPORT_DIR="${REPORT_DIR:-$ROOT/reports}"
mkdir -p "$REPORT_DIR"

if [[ -d venv ]]; then
  # shellcheck disable=SC1091
  source venv/bin/activate
fi

HTML_ARGS=()
if python -c "import pytest_html" 2>/dev/null; then
  HTML_ARGS=(
    --html="$REPORT_DIR/report.html"
    --self-contained-html
  )
fi

echo "==> Running pytest (unit + api)..."
pytest \
  --cov \
  --cov-config=.coveragerc \
  --cov-fail-under=90 \
  --cov-report=term-missing \
  --cov-report=html:"$REPORT_DIR/coverage" \
  --cov-report=xml:"$REPORT_DIR/coverage.xml" \
  --junitxml="$REPORT_DIR/junit.xml" \
  "${HTML_ARGS[@]}" \
  "$@"

echo ""
echo "==> Reports written to: $REPORT_DIR"
echo "    - Terminal summary: above"
echo "    - JUnit XML:         $REPORT_DIR/junit.xml"
echo "    - Coverage HTML:     $REPORT_DIR/coverage/index.html"
echo "    - Coverage XML:      $REPORT_DIR/coverage.xml"
if [[ ${#HTML_ARGS[@]} -gt 0 ]]; then
  echo "    - HTML test report:  $REPORT_DIR/report.html"
else
  echo "    - HTML test report:  (install pytest-html for report.html)"
fi
