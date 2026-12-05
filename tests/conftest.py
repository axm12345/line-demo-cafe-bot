import os
import sys
from pathlib import Path

os.environ.setdefault("LINE_CHANNEL_SECRET", "test-secret")
os.environ.setdefault("LINE_CHANNEL_ACCESS_TOKEN", "test-token")
os.environ.setdefault("ANTHROPIC_API_KEY", "test-key")
os.environ.setdefault("OWNER_USER_ID", "Uowner")

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
