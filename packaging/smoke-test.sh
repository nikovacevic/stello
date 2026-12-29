#!/bin/sh
# Checks that a standalone build works as users will use it: it clones a project over HTTPS,
# then sets up and runs an app. Everything it creates is temporary.
#
#   sh packaging/smoke-test.sh dist/bin/stello/stello

set -eu

stello="$(cd "$(dirname "$1")" && pwd)/$(basename "$1")"
tmp="$(mktemp -d)"
trap 'rm -rf "$tmp"' EXIT
export STELLO_HOME="$tmp/home"

"$stello" --version

# HTTPS makes git load the system's network libraries, which the binary's own could break.
"$stello" install remote https://github.com/nikovacevic/stello.git --no-prepare

mkdir "$tmp/project"
cd "$tmp/project"
cat >stello.yaml <<'YAML'
applications:
  - name: hello
    dir: .
    runtime: python@3.13
    dependencies: ./requirements.txt
    run: python hello.py
    args:
      - name: name
        default: world
YAML
echo "certifi==2025.1.31" >requirements.txt
# The app uses HTTPS too, for the same reason.
cat >hello.py <<'PY'
import ssl
import sys
import urllib.request

import certifi

context = ssl.create_default_context(cafile=certifi.where())
urllib.request.urlopen("https://github.com", context=context).close()
print("Hello,", sys.argv[2])
PY
git init -q
git add .
git -c user.name=test -c user.email=test@example.com -c commit.gpgsign=false commit -qm test

"$stello" install local "$tmp/project"
output="$("$stello" run local/hello --set name=Ada)"
[ "$output" = "Hello, Ada" ] || {
	echo "error: unexpected output: $output" >&2
	exit 1
}
echo "Smoke test passed."
