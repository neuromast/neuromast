"""Reproduce a failed server launch using the command registered with the host."""

import os
import shlex
import subprocess
from pathlib import Path

registration = Path("examples/stories/claude-code/add.sh").read_text()
command = [os.path.expandvars(word) for word in shlex.split(registration)[5:]]
command[command.index("--sim")] = "--smi"
failed = subprocess.run(command, capture_output=True, text=True, timeout=15, check=False)
expected = "neuromast: error: unrecognized arguments: --smi"
assert failed.returncode == 2 and expected in failed.stderr and not failed.stdout, failed
print(expected)
