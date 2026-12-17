#!/usr/bin/env bash
# Full local regression: every check CI runs, in one command. Exit code != 0 on any failure.
# Usage (Git Bash): scripts/verify_all.sh
set -u
cd "$(dirname "$0")/.."
PY=services/analytics/.venv/Scripts/python
[ -x "$PY" ] || PY=services/analytics/.venv/bin/python
fail=0
step() { local name="$1"; shift; if out=$("$@" 2>&1); then echo "PASS  $name"; else echo "FAIL  $name"; echo "$out" | tail -25; fail=1; fi; }

if command -v deno >/dev/null 2>&1; then
  step "deno check"  deno task check
  step "deno lint"   deno task lint
  step "deno test"   deno task test
else
  echo "SKIP  deno (not installed)"
fi
step "ruff check"    bash -c "cd services/analytics && ../../$PY -m ruff check ."
step "ruff format"   bash -c "cd services/analytics && ../../$PY -m ruff format --check ."
step "pytest"        bash -c "cd services/analytics && ../../$PY -m pytest -p no:cacheprovider"
step "pip-audit"     bash -c "cd services/analytics && ../../$PY -m pip_audit -r requirements.txt --progress-spinner off"
step "secrets"       bash -c "git ls-files -z --cached --others --exclude-standard | xargs -0 services/analytics/.venv/Scripts/detect-secrets-hook --baseline .secrets.baseline"
echo "pytest summary: $(cd services/analytics && ../../$PY -m pytest -p no:cacheprovider 2>&1 | grep -E "passed|failed" | tail -1)"
exit $fail
