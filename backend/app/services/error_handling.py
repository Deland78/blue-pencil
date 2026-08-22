"""Endpoint error handling decorator for consistent try/catch behavior."""
import functools
import inspect
import logging

from fastapi import HTTPException

logger = logging.getLogger(__name__)


def handle_endpoint_errors(operation_name: str):
    """Wrap a route handler with consistent error handling.

    - Re-raises HTTPException as-is
    - Catches all other exceptions, logs with exc_info, returns sanitized 500
    """
    def decorator(func):
        if inspect.iscoroutinefunction(func):
            @functools.wraps(func)
            async def async_wrapper(*args, **kwargs):
                try:
                    return await func(*args, **kwargs)
                except HTTPException:
                    raise
                except ValueError as e:
                    raise HTTPException(status_code=400, detail=str(e))
                except Exception as e:
                    logger.error(
                        f"[{operation_name}] {e}", exc_info=True
                    )
                    raise HTTPException(
                        status_code=500,
                        detail="An internal error occurred",
                    )
            return async_wrapper
        else:
            @functools.wraps(func)
            def sync_wrapper(*args, **kwargs):
                try:
                    return func(*args, **kwargs)
                except HTTPException:
                    raise
                except ValueError as e:
                    raise HTTPException(status_code=400, detail=str(e))
                except Exception as e:
                    logger.error(
                        f"[{operation_name}] {e}", exc_info=True
                    )
                    raise HTTPException(
                        status_code=500,
                        detail="An internal error occurred",
                    )
            return sync_wrapper
    return decorator
