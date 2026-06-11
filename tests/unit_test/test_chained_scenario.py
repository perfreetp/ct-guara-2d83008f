import logging
import os
import pytest
from unittest.mock import patch
from guara.transaction import Application
from guara.transaction import AbstractTransaction as SyncTransaction
from guara.asynchronous.transaction import Application as AsyncApp
from guara.asynchronous.abstract_transaction import AbstractTransaction as AsyncTransaction


# ── shared rollback tracker ──

rollback_log = []


# ── sync transaction fixtures ──


class CreateOrder(SyncTransaction):
    def do(self, **kwargs):
        return "order_created"

    def undo(self):
        rollback_log.append("CreateOrder")


class DeductStock(SyncTransaction):
    def do(self, **kwargs):
        return "stock_deducted"

    def undo(self):
        rollback_log.append("DeductStock")


class CheckBalanceFail(SyncTransaction):
    def do(self, **kwargs):
        raise Exception("Balance check failed")


class TxOkA(SyncTransaction):
    def do(self, **kwargs):
        return "a"

    def undo(self):
        rollback_log.append("TxOkA")


class TxBadUndo(SyncTransaction):
    def do(self, **kwargs):
        return "b"

    def undo(self):
        rollback_log.append("TxBadUndo")
        raise RuntimeError("undo exploded")


class TxOkC(SyncTransaction):
    def do(self, **kwargs):
        return "c"

    def undo(self):
        rollback_log.append("TxOkC")


class SecretTransaction(SyncTransaction):
    def do(self, **kwargs):
        raise Exception("something went wrong")


class SecretSuccessTx(SyncTransaction):
    def do(self, **kwargs):
        return "ok"

    def undo(self):
        raise RuntimeError("undo failed")


# ── sync tests ──


class TestRetryFailureRollback:
    def test_only_succeeded_steps_rolled_back_in_lifo_order(self):
        rollback_log.clear()
        with patch.dict(os.environ, {"GUARA_RETRIES_ON_FAILURE": "1"}):
            app = Application()
            with pytest.raises(Exception, match="Balance check failed"):
                app.given(CreateOrder).when(DeductStock).and_(CheckBalanceFail)

            app.undo()
            assert rollback_log == ["DeductStock", "CreateOrder"]

    def test_second_undo_is_noop(self):
        rollback_log.clear()
        with patch.dict(os.environ, {"GUARA_RETRIES_ON_FAILURE": "1"}):
            app = Application()
            with pytest.raises(Exception):
                app.given(CreateOrder).when(DeductStock).and_(CheckBalanceFail)

            app.undo()
            app.undo()
            assert rollback_log == ["DeductStock", "CreateOrder"]


class TestRollbackSelfFailure:
    def test_failing_undo_does_not_block_others(self):
        rollback_log.clear()
        app = Application()
        app.at(TxOkA).at(TxBadUndo).at(TxOkC)
        app.undo()
        assert "TxOkC" in rollback_log
        assert "TxBadUndo" in rollback_log
        assert "TxOkA" in rollback_log
        assert rollback_log.index("TxOkC") < rollback_log.index("TxOkA")

    def test_rollback_error_is_logged(self, caplog):
        rollback_log.clear()
        caplog.set_level(logging.ERROR)
        app = Application()
        app.at(TxOkA).at(TxBadUndo).at(TxOkC)
        app.undo()
        assert "Rollback failed" in caplog.text
        assert "TxBadUndo" in caplog.text


class TestSecretMaskingOnRetry:
    def test_secret_value_not_in_retry_logs(self, caplog):
        caplog.set_level(logging.DEBUG)
        secret_value = "super-secret-token-12345"
        with patch.dict(os.environ, {"GUARA_RETRIES_ON_FAILURE": "2"}):
            app = Application()
            with pytest.raises(Exception):
                app.at(SecretTransaction, my_secret_key=secret_value)

        assert secret_value not in caplog.text
        assert "*****" in caplog.text

    def test_secret_value_not_in_rollback_error_logs(self, caplog):
        caplog.set_level(logging.DEBUG)
        secret_value = "private-api-key-xyz"
        app = Application()
        app.at(SecretSuccessTx, my_secret_token=secret_value)
        app.undo()
        assert secret_value not in caplog.text
        assert "Rollback failed" in caplog.text


# ── async transaction fixtures ──


class AsyncCreateOrder(AsyncTransaction):
    async def do(self, **kwargs):
        return "order_created"

    async def undo(self):
        rollback_log.append("AsyncCreateOrder")


class AsyncDeductStock(AsyncTransaction):
    async def do(self, **kwargs):
        return "stock_deducted"

    async def undo(self):
        rollback_log.append("AsyncDeductStock")


class AsyncCheckBalanceFail(AsyncTransaction):
    async def do(self, **kwargs):
        raise Exception("Balance check failed")


class AsyncTxOkA(AsyncTransaction):
    async def do(self, **kwargs):
        return "a"

    async def undo(self):
        rollback_log.append("AsyncTxOkA")


class AsyncTxBadUndo(AsyncTransaction):
    async def do(self, **kwargs):
        return "b"

    async def undo(self):
        rollback_log.append("AsyncTxBadUndo")
        raise RuntimeError("async undo exploded")


class AsyncTxOkC(AsyncTransaction):
    async def do(self, **kwargs):
        return "c"

    async def undo(self):
        rollback_log.append("AsyncTxOkC")


# ── async tests ──


class TestAsyncChainedUndo:
    @pytest.mark.asyncio
    async def test_async_undo_lifo_order(self):
        rollback_log.clear()
        app = AsyncApp()
        await app.given(AsyncCreateOrder).when(AsyncDeductStock).perform()
        await app.undo()
        assert rollback_log == ["AsyncDeductStock", "AsyncCreateOrder"]

    @pytest.mark.asyncio
    async def test_async_second_undo_is_noop(self):
        rollback_log.clear()
        app = AsyncApp()
        await app.given(AsyncCreateOrder).when(AsyncDeductStock).perform()
        await app.undo()
        await app.undo()
        assert rollback_log == ["AsyncDeductStock", "AsyncCreateOrder"]


class TestAsyncRetryFailureRollback:
    @pytest.mark.asyncio
    async def test_async_only_succeeded_steps_rolled_back(self):
        rollback_log.clear()
        with patch.dict(os.environ, {"GUARA_RETRIES_ON_FAILURE": "1"}):
            app = AsyncApp()
            with pytest.raises(Exception, match="Balance check failed"):
                await (
                    app.given(AsyncCreateOrder)
                    .when(AsyncDeductStock)
                    .and_(AsyncCheckBalanceFail)
                    .perform()
                )
            await app.undo()
            assert rollback_log == ["AsyncDeductStock", "AsyncCreateOrder"]


class TestAsyncRollbackSelfFailure:
    @pytest.mark.asyncio
    async def test_async_failing_undo_does_not_block_others(self):
        rollback_log.clear()
        app = AsyncApp()
        await app.at(AsyncTxOkA).at(AsyncTxBadUndo).at(AsyncTxOkC).perform()
        await app.undo()
        assert "AsyncTxOkC" in rollback_log
        assert "AsyncTxBadUndo" in rollback_log
        assert "AsyncTxOkA" in rollback_log
        assert rollback_log.index("AsyncTxOkC") < rollback_log.index("AsyncTxOkA")

    @pytest.mark.asyncio
    async def test_async_rollback_error_is_logged(self, caplog):
        rollback_log.clear()
        caplog.set_level(logging.ERROR)
        app = AsyncApp()
        await app.at(AsyncTxOkA).at(AsyncTxBadUndo).at(AsyncTxOkC).perform()
        await app.undo()
        assert "Rollback failed" in caplog.text
        assert "AsyncTxBadUndo" in caplog.text
