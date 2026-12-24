import sys
import logging
import threading
import traceback
import faulthandler

from pathlib import Path
from datetime import datetime
from logging.handlers import RotatingFileHandler

BASE_DIR = Path(__file__).resolve().parent
LOG_DIR = BASE_DIR / "logs"
LOG_DIR.mkdir(exist_ok=True)

LOG_FILE = LOG_DIR / "debug.log"

logger = logging.getLogger("VideoEditor")
logger.setLevel(logging.DEBUG)
logger.propagate = False

formatter = logging.Formatter(
    "[%(asctime)s] [%(levelname)s] %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S"
)

file_handler = RotatingFileHandler(
    LOG_FILE,
    maxBytes=5 * 1024 * 1024,
    backupCount=3,
    encoding="utf-8"
)

console_handler = logging.StreamHandler(sys.stdout)

for handler in (file_handler, console_handler):
    handler.setFormatter(formatter)
    logger.addHandler(handler)


def info(component, message):
    logger.info("[%s] %s", component, message)


def warning(component, message):
    logger.warning("[%s] %s", component, message)


def error(component, message):
    logger.error("[%s] %s", component, message)


def exception(component, message):
    logger.exception("[%s] %s", component, message)


def python_exception(exc_type, exc_value, exc_traceback):
    if issubclass(exc_type, KeyboardInterrupt):
        return

    logger.critical(
        "[PYTHON] Unhandled exception\n%s",
        "".join(traceback.format_exception(
            exc_type,
            exc_value,
            exc_traceback
        ))
    )


def thread_exception(args):
    logger.critical(
        "[THREAD] Unhandled exception in %s\n%s",
        args.thread.name,
        "".join(traceback.format_exception(
            args.exc_type,
            args.exc_value,
            args.exc_traceback
        ))
    )


def qt_message_handler(mode, context, message):
    # Escribir directamente evita una posible recursión en Qt.
    location = ""

    if context.file:
        location = f" | {context.file}:{context.line}"

    if context.function:
        location += f" | {context.function}"

    category = context.category or "Qt"

    # Evitar inundar el registro con mensajes repetitivos de bajo nivel.
    if mode.name == "QtDebugMsg":
        return

    text = f"[QT] [{category}] {message}{location}"

    if mode.name in ("QtCriticalMsg", "QtFatalMsg"):
        logger.error(text)
    elif mode.name == "QtWarningMsg":
        logger.warning(text)
    else:
        logger.info(text)


def install():
    from PySide6.QtCore import qInstallMessageHandler

    sys.excepthook = python_exception
    threading.excepthook = thread_exception
    qInstallMessageHandler(qt_message_handler)

    # Captura información de fallos fatales cuando Python puede hacerlo.
    faulthandler.enable()

    logger.info("=" * 60)
    info("SYSTEM", "Debug session started")
    info("SYSTEM", f"Python: {sys.version}")
    info("SYSTEM", f"Log file: {LOG_FILE}")
    logger.info("=" * 60)
