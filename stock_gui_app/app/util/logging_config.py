import logging, sys

# Proper logging format; previous version had an extra space after '%' causing formatting errors
_DEF_FORMAT = "%(asctime)s | %(levelname)-8s | %(name)s | %(message)s"

_INITIALIZED = False

def init_logger(level: str = "INFO"):
    global _INITIALIZED
    if _INITIALIZED:
        return
    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(logging.Formatter(_DEF_FORMAT))
    root = logging.getLogger()
    root.handlers.clear()
    root.addHandler(handler)
    root.setLevel(level.upper())
    _INITIALIZED = True

__all__ = ["init_logger"]
