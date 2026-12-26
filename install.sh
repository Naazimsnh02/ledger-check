#!/bin/bash

# Copyright 2026 Google LLC
#
# Licensed under the Apache License, Version 2.0 (the "License");
# you may not use this file except in compliance with the License.
# You may obtain a copy of the License at
#
#     http://www.apache.org/licenses/LICENSE-2.0
#
# Unless required by applicable law or agreed to in writing, software
# distributed under the License is distributed on an "AS IS" BASIS,
# WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
# See the License for the specific language governing permissions and
# limitations under the License.

# Build step: the pinned agy and Claude Code binaries and a Python venv for serve.py, all under
# /opt/harness. Both CLIs are always there: serve.py picks the one for the model in submission.yaml.
set -euo pipefail
# agy 1.5.21: the release the dev runs used (its model list has Gemini 4 Neon,
# Carbon and Hydrogen; 1.4.10 does not)
AGY_URL=https://storage.googleapis.com/antigravity-public/antigravity-cli/1.5.21-6662629461196800/linux-x64/cli_linux_x64.tar.gz
AGY_SHA512=bc704c0539f15dcf6f9b0661a68a2a5c18d63ef5e87061b677200e0c2f44cb93ab8920fd3db609cd54b061559620734955112fdc64900ddaa7c48ad621dc06ae
curl -fsSL --retry 5 --retry-delay 5 --retry-all-errors "$AGY_URL" -o /tmp/agy.tar.gz
echo "$AGY_SHA512  /tmp/agy.tar.gz" | sha512sum -c -
mkdir -p /opt/harness/bin
tar -xzf /tmp/agy.tar.gz -C /opt/harness/bin antigravity
mv /opt/harness/bin/antigravity /opt/harness/bin/agy
rm /tmp/agy.tar.gz
uv venv --python 3.12 /opt/harness/venv
uv pip install --python /opt/harness/venv/bin/python -r "$(dirname "$0")/requirements.txt"
# The Claude Code CLI by the official native installer (it verifies the
# download's checksum), at a fixed version.
CLAUDE_HOME=$(mktemp -d)
curl -fsSL --retry 5 --retry-delay 5 --retry-all-errors https://claude.ai/install.sh -o "$CLAUDE_HOME/install.sh"
for try in 1 2 3; do
  HOME="$CLAUDE_HOME" bash "$CLAUDE_HOME/install.sh" "${CLAUDE_VERSION:-2.1.358}" && break
  [ "$try" -lt 3 ] || exit 1
  sleep 10
done
# ~/.local/bin/claude is a link into the home folder: copy the binary itself
cp -L "$CLAUDE_HOME/.local/bin/claude" /opt/harness/bin/claude
chmod 755 /opt/harness/bin/claude
HOME="$CLAUDE_HOME" DISABLE_AUTOUPDATER=1 /opt/harness/bin/claude --version
rm -rf "$CLAUDE_HOME"
