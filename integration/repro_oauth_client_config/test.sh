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
#
# Integration Test: OAuth client configuration
#
# Verifies that `colab` signs in with the configured OAuth client and a loopback
# redirect, and fails when no client is configured or when stdin is not a
# terminal (`script` provides one for the sign-in check). Runs against
# a throwaway HOME. No VM is allocated.
#

set -u

export UV_CACHE_DIR="${UV_CACHE_DIR:-$HOME/.cache/uv}"

TMP_DIR=$(mktemp -d)
trap 'rm -rf "$TMP_DIR"' EXIT
OUT="$TMP_DIR/out.log"

fail() {
    echo "[FAILURE] $1"
    cat "$OUT"
    exit 1
}

echo "[*] No client config: expecting an error and no sign-in URL"
if HOME="$TMP_DIR" timeout 60 uv run colab sessions < /dev/null > "$OUT" 2>&1; then
    fail "Command succeeded without a client config."
fi
grep -q "OAuth client config not found" "$OUT" || fail "Missing-config error not shown."
grep -q "accounts.google.com" "$OUT" && fail "A sign-in URL was printed."

echo "[*] Client config present: expecting its id and a loopback redirect"
cat > "$TMP_DIR/.colab-cli-oauth-config.json" <<'EOF'
{"installed": {"client_id": "test-client", "client_secret": "s",
  "auth_uri": "https://accounts.google.com/o/oauth2/auth",
  "token_uri": "https://oauth2.googleapis.com/token"}}
EOF
HOME="$TMP_DIR" timeout 60 script -qec "uv run colab sessions" /dev/null < /dev/null > "$OUT" 2>&1
grep -q "client_id=test-client&" "$OUT" || fail "URL does not use the configured client."
grep -q "redirect_uri=http%3A%2F%2Flocalhost&" "$OUT" || fail "URL does not redirect to loopback."

echo "[*] Piped stdin: expecting a refusal instead of reading a code from it"
if echo "print(1)" | HOME="$TMP_DIR" timeout 60 uv run colab sessions > "$OUT" 2>&1; then
    fail "Command succeeded without signing in."
fi
grep -q "input is not a terminal" "$OUT" || fail "Refusal not shown."
grep -q "accounts.google.com" "$OUT" && fail "A sign-in URL was printed."

echo "[SUCCESS] Only the configured OAuth client is used."
