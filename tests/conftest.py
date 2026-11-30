"""Tests never touch the real app folders: everything goes to build/test-home-default unless a test sets its own."""
import os
from pathlib import Path

os.environ.setdefault("PHONEHARBOR_HOME", str(Path(__file__).resolve().parents[1] / "build" / "test-home-default"))
