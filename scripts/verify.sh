#!/usr/bin/env bash
# Gate for every change. Run from anywhere inside the repo.
set -uo pipefail

ROOT="$(git rev-parse --show-toplevel)"
PY="$ROOT/.venv/bin/python"
RUFF="$ROOT/.venv/bin/ruff"
LOG="$(mktemp)"
trap 'rm -f "$LOG"' EXIT
failed=()

step() {
    local name="$1"; shift
    if (cd "$ROOT" && "$@") >"$LOG" 2>&1; then
        echo "PASS: $name"
    else
        echo "FAIL: $name"
        tail -40 "$LOG" | sed 's/^/    /'
        failed+=("$name")
    fi
}

check_json() {
    "$PY" - <<'EOF'
import json, pathlib, sys
ok = True
manifests = list(pathlib.Path("custom_components").glob("*/manifest.json"))
if len(manifests) != 1:
    print(f"expected exactly one custom_components/*/manifest.json, found {len(manifests)}")
    sys.exit(1)
m = json.loads(manifests[0].read_text())
keys = list(m)
want = ["domain", "name"] + sorted(k for k in keys if k not in ("domain", "name"))
if keys != want:
    print("manifest.json keys must be domain, name, then alphabetical:", keys); ok = False
if m.get("domain") != manifests[0].parent.name:
    print("manifest domain must match its folder name"); ok = False
for k in ("version", "documentation", "issue_tracker", "codeowners", "iot_class", "integration_type"):
    if k not in m:
        print(f"manifest.json is missing {k}"); ok = False
if m.get("requirements"):
    print("manifest.json must not add requirements"); ok = False
h = json.loads(pathlib.Path("hacs.json").read_text())
if "name" not in h:
    print("hacs.json is missing name"); ok = False
for p in pathlib.Path("custom_components").rglob("*.json"):
    json.loads(p.read_text())
sys.exit(0 if ok else 1)
EOF
}

step "manifest/hacs.json" check_json
step "ruff check" "$RUFF" check .
step "ruff format" "$RUFF" format --check .
step "pyright" "$ROOT/.venv/bin/pyright"
step "pytest" "$PY" -m pytest -q -p no:cacheprovider tests

if [[ ${#failed[@]} -eq 0 ]]; then
    echo "VERIFY: ALL PASS"
else
    echo "VERIFY: FAILED (${failed[*]})"
    exit 1
fi
