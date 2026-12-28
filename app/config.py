import os
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
HOME = Path(os.environ.get("LOCALAPPDATA", Path.home())) / "SmartAttendance"
# Data lives outside the project folder so OneDrive and Git never pick up personal or face data.
DATA_DIR = Path(os.environ.get("SA_DATA") or HOME / "data")
MODELS_DIR = Path(os.environ.get("SA_MODELS") or HOME / "models")
DEMO_MODE = os.environ.get("SA_DEMO") == "1"
TEACHER_CODE = os.environ.get("SA_TEACHER_CODE", "TEACH-2026")
DEVICE_TOKEN = os.environ.get("SA_DEVICE_TOKEN", "local-reader")
