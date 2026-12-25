"""Make the repository's synthetic validator available only during testing."""

import sys
from pathlib import Path

sys.path.append(str(Path(__file__).resolve().parents[2]))
