"""Tests for the endpoint error handling decorator."""
import pytest
from unittest.mock import patch
from fastapi import HTTPException

from app.services.error_handling import handle_endpoint_errors


class TestHandleEndpointErrors:
    """Test the handle_endpoint_errors decorator."""

    def test_sync_handler_success(self):
        @handle_endpoint_errors("test_op")
        def handler():
            return {"ok": True}

        assert handler() == {"ok": True}

    def test_sync_handler_http_exception_passthrough(self):
        @handle_endpoint_errors("test_op")
        def handler():
            raise HTTPException(status_code=404, detail="Not found")

        with pytest.raises(HTTPException) as exc_info:
            handler()
        assert exc_info.value.status_code == 404
        assert exc_info.value.detail == "Not found"

    def test_sync_handler_value_error_returns_400(self):
        @handle_endpoint_errors("test_op")
        def handler():
            raise ValueError("something broke")

        with pytest.raises(HTTPException) as exc_info:
            handler()
        assert exc_info.value.status_code == 400
        assert exc_info.value.detail == "something broke"

    def test_sync_handler_generic_exception_returns_500(self):
        @handle_endpoint_errors("test_op")
        def handler():
            raise RuntimeError("something broke")

        with pytest.raises(HTTPException) as exc_info:
            handler()
        assert exc_info.value.status_code == 500
        assert exc_info.value.detail == "An internal error occurred"

    @pytest.mark.anyio
    async def test_async_handler_success(self):
        @handle_endpoint_errors("test_op")
        async def handler():
            return {"ok": True}

        assert await handler() == {"ok": True}

    @pytest.mark.anyio
    async def test_async_handler_http_exception_passthrough(self):
        @handle_endpoint_errors("test_op")
        async def handler():
            raise HTTPException(status_code=403, detail="Forbidden")

        with pytest.raises(HTTPException) as exc_info:
            await handler()
        assert exc_info.value.status_code == 403

    @pytest.mark.anyio
    async def test_async_handler_value_error_returns_400(self):
        @handle_endpoint_errors("test_op")
        async def handler():
            raise ValueError("bad input")

        with pytest.raises(HTTPException) as exc_info:
            await handler()
        assert exc_info.value.status_code == 400
        assert exc_info.value.detail == "bad input"

    @pytest.mark.anyio
    async def test_async_handler_generic_exception_returns_500(self):
        @handle_endpoint_errors("test_op")
        async def handler():
            raise RuntimeError("crash")

        with pytest.raises(HTTPException) as exc_info:
            await handler()
        assert exc_info.value.status_code == 500
        assert exc_info.value.detail == "An internal error occurred"

    def test_generic_exception_is_logged(self):
        @handle_endpoint_errors("test_op")
        def handler():
            raise RuntimeError("logged error")

        with patch("app.services.error_handling.logger") as mock_logger:
            with pytest.raises(HTTPException):
                handler()
            mock_logger.error.assert_called_once()
            assert "test_op" in mock_logger.error.call_args[0][0]
