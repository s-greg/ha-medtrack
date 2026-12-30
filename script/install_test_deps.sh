#!/usr/bin/env bash
# Install the test dependencies the way Home Assistant itself is installed.
#
# usage (inside an activated venv): bash script/install_test_deps.sh [requirements file]
#   requirements_test.txt      newest Home Assistant (pytest-homeassistant, default)
#   requirements_test_min.txt  our minimum, 2026.10 (pytest-homeassistant-custom-component)
#
# The requirements file pins the test toolkit, which pins one homeassistant
# release. Home Assistant's own dependencies (for example homeassistant ->
# home-assistant-bluetooth -> habluetooth) only have minimum versions; a real
# Home Assistant install pins them with its package_constraints.txt. Without
# those constraints pip takes the newest versions, which can break the test
# toolkit (habluetooth 10 removed util.recover_adapter, which the 2026.10
# toolkit patches in every test).
#
# So: look up which homeassistant version the pinned toolkit needs, and
# install with that release's package_constraints.txt. Used by CI and in WSL.
set -euo pipefail
cd "$(dirname "$0")/.."
requirements=${1:-requirements_test.txt}

read -r package version < <(sed -nE \
  's/^(pytest-homeassistant(-custom-component)?)==([^ #]+).*/\1 \3/p' "$requirements")
if [ -z "${version:-}" ]; then
  echo "$requirements must pin pytest-homeassistant (or pytest-homeassistant-custom-component)==<version>" >&2
  exit 1
fi
ha=$(curl -fsSL "https://pypi.org/pypi/${package}/${version}/json" |
  python3 -c 'import json, re, sys
reqs = json.load(sys.stdin)["info"]["requires_dist"]
print(next(m.group(1) for r in reqs if (m := re.match(r"homeassistant\s*==\s*([\w.]+)", r))))')
constraints="https://raw.githubusercontent.com/home-assistant/core/${ha}/homeassistant/package_constraints.txt"
echo "${package} ${version} -> homeassistant ${ha}"
echo "constraints: ${constraints}"
python3 -m pip install -r "$requirements" -c "${constraints}"
