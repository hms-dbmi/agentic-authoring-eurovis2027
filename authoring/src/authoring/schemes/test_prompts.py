"""verify_prompts.py under pytest.

Run as its own process: it imports every scheme's prompt module, and those all
share the module name `prompt`, so importing
them into the pytest process could hand a later test the wrong scheme's prompts.
"""

import subprocess
import sys
from pathlib import Path


def test_every_scheme_prompt_assembles():
    script = Path(__file__).with_name("verify_prompts.py")
    r = subprocess.run([sys.executable, str(script)], capture_output=True, text=True)
    assert r.returncode == 0, r.stdout[-3000:] + r.stderr[-2000:]
