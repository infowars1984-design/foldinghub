"""Start the Folding Hub server and also write everything it logs to server.log (next to start-server.bat).
Run from the server folder:  python run_logged.py   (start-server.bat does this for you)."""
import os, sys, logging.handlers
import uvicorn
from uvicorn.config import LOGGING_CONFIG

LOG = os.environ.get("SERVER_LOG") or os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "server.log")
cfg = LOGGING_CONFIG
cfg["handlers"]["file"] = {"class": "logging.handlers.RotatingFileHandler", "filename": os.path.abspath(LOG),
                           "maxBytes": 5_000_000, "backupCount": 3, "encoding": "utf-8", "formatter": "filefmt"}
cfg["formatters"]["filefmt"] = {"format": "%(asctime)s %(levelname)s %(message)s"}
for name in ("uvicorn", "uvicorn.access"):
    cfg["loggers"].setdefault(name, {"handlers": [], "level": "INFO", "propagate": False})
    cfg["loggers"][name]["handlers"] = list(cfg["loggers"][name].get("handlers", [])) + ["file"]
cfg["loggers"]["root"] = {"handlers": ["file", "default"], "level": "WARNING"}   # app warnings and errors too

if __name__ == "__main__":
    uvicorn.run("app:app", host=os.environ.get("HOST", "0.0.0.0"), port=int(os.environ.get("PORT", "8000")), log_config=cfg)
