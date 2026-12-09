"""Optional notifications and progress records must not interrupt the operation they describe."""
from contextlib import contextmanager
import logging

logger = logging.getLogger(__name__)


@contextmanager
def best_effort(operation: str):
    """Keep the primary result; log the operation and error class without its payload."""
    try:
        yield
    except Exception as exc:
        logger.warning("Optional operation failed: %s (%s)", operation, type(exc).__name__)
