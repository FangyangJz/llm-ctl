"""Machine-specific model storage lives outside the repository."""
from pathlib import Path

_setting = Path.home() / ".config/llm-ctl/storage-root"
STORAGE_ROOT = Path("/srv/llm-ctl")
if _setting.is_file():
    _configured = Path(_setting.read_text().strip()).expanduser()
    if _configured.is_absolute():
        STORAGE_ROOT = _configured
