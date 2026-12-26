import os
import sys
import tempfile
from pathlib import Path

os.environ["AIAGENT_DATA"] = tempfile.mkdtemp(prefix="cc-test-")   # never touch the real database
os.environ["MAX_CALLS"] = "15"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
