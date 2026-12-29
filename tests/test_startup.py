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

import subprocess
import sys

HEAVY_MODULES = [
    "google.auth",
    "html2text",
    "jupyter_kernel_client",
    "nbformat",
    "prompt_toolkit",
    "requests",
    "rich.console",
]


def test_cli_startup_does_not_load_heavy_modules():
    """Every command pays for what the CLI imports at startup."""
    code = (
        "import sys, colab_cli.cli; "
        f"print([m for m in {HEAVY_MODULES!r} if m in sys.modules])"
    )
    output = subprocess.check_output([sys.executable, "-c", code], encoding="utf-8")
    assert output.strip() == "[]"
