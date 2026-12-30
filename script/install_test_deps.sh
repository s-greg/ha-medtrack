#!/usr/bin/env bash
# Install the test dependencies the way Home Assistant itself is installed.
#
# requirements_test.txt pins pytest-homeassistant-custom-component, which pins
# one homeassistant release. Home Assistant's own dependencies (for example
# homeassistant -> home-assistant-bluetooth -> habluetooth) only have minimum
# versions; a real Home Assistant install pins them with its
# package_constraints.txt. Without those constraints pip takes the newest
# versions, which can break the test toolkit (habluetooth 10 removed
# util.recover_adapter, which the toolkit patches in every test).
#
# So: look up which homeassistant version the pinned toolkit needs, and
# install with that release's package_constraints.txt.
# Used by CI and in WSL (inside an activated venv): bash script/install_test_deps.sh
set -euo pipefail
cd "$(dirname "$0")/.."

phcc=$(sed -nE 's/^pytest-homeassistant-custom-component==([^ #]+).*/\1/p' requirements_test.txt)
if [ -z "$phcc" ]; then
  echo "requirements_test.txt must pin pytest-homeassistant-custom-component==<version>" >&2
  exit 1
fi
ha=$(curl -fsSL "https://pypi.org/pypi/pytest-homeassistant-custom-component/${phcc}/json" |
  python3 -c 'import json, re, sys
reqs = json.load(sys.stdin)["info"]["requires_dist"]
print(next(m.group(1) for r in reqs if (m := re.match(r"homeassistant\s*==\s*([\w.]+)", r))))')
constraints="https://raw.githubusercontent.com/home-assistant/core/${ha}/homeassistant/package_constraints.txt"
echo "pytest-homeassistant-custom-component ${phcc} -> homeassistant ${ha}"
echo "constraints: ${constraints}"
python3 -m pip install -r requirements_test.txt -c "${constraints}"
