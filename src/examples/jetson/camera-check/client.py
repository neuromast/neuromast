"""Read the sample through the Neuromast MCP client."""

import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))

from demo import main  # noqa: E402

if __name__ == "__main__":
    main(HERE)
