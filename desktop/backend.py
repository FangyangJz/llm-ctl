"""Local server bundled with the desktop AppImage."""
import os
import uvicorn
from web.server import app

if __name__ == "__main__":
    uvicorn.run(app, host="127.0.0.1", port=int(os.getenv("LLM_WEB_PORT", "8765")),
                loop="asyncio", http="h11", ws="none", access_log=False,
                timeout_graceful_shutdown=5)
