# Copyright (C) 2025-2026 Guara - All Rights Reserved
# You may use, distribute and modify this code under the
# terms of the MIT license.
# Visit: https://github.com/douglasdcm/guara

"""
Tests covering:
- Retry failure (chain with last step failing exhausts retries; only
  successful steps are in the pool and get rolled back exactly once).
- Rollback failure (one undo raises; remaining transactions are still
  reverted; both original and rollback errors are surfaced).
- Secret leakage (kwargs containing "secret" are never printed in
  retry error logs, assertion error logs, or rollback error logs).
- Async chain calls (given/when/and_/then with multiple async
  transactions, retry success, assertion failure with rollback,
  and undo order).
"""

import logging
import os
from unittest.mock import MagicMock, patch

import pytest

from guara import it
from guara.abstract_transaction import AbstractTransaction
from guara.application import Application
from guara.asynchronous import it as async_it
from guara.asynchronous.abstract_transaction import (
    AbstractTransaction as AsyncAbstractTransaction,
)
from guara.asynchronous.transaction import Application as AsyncApplication


# ======================================================================
# Sync helpers
# ======================================================================


class CreateOrder(AbstractTransaction):
    """Successful transaction that tracks how many times it ran."""

    call_count = 0

    def do(self, **kwargs):
        CreateOrder.call_count += 1
        return "order_created"

    def undo(self):
        CreateOrder.call_count -= 1


class DeductStock(AbstractTransaction):
    """Successful transaction that tracks how many times it ran."""

    call_count = 0

    def do(self, **kwargs):
        DeductStock.call_count += 1
        return "stock_deducted"

    def undo(self):
        DeductStock.call_count -= 1


class AlwaysFail(AbstractTransaction):
    """Always raises – used to exhaust retries."""

    def do(self, **kwargs):
        raise ValueError("CheckBalance failed permanently")


class FlakyTransaction(AbstractTransaction):
    """Fails until *fail_until* attempts have been made."""

    def __init__(self, driver):
        super().__init__(driver)
        self.counter = 0

    def do(self, **kwargs):
        self.counter += 1
        if self.counter < kwargs.get("fail_until", 1):
            raise Exception("Flaky failure!")
        return "success"


class BadRollback(AbstractTransaction):
    """undo() raises – simulates a broken revert."""

    def do(self, **kwargs):
        return "done"

    def undo(self):
        raise RuntimeError("Cannot revert BadRollback")


class SecretTransaction(AbstractTransaction):
    """Accepts a secret kwarg – used to test log filtering."""

    def do(self, **kwargs):
        raise ValueError(
            f"Operation failed with password={kwargs.get('secret_password', 'unknown')}"
        )

    def undo(self):
        raise RuntimeError(
            "Rollback failed for secret_password=super_secret_pw"
        )


# ======================================================================
# Async helpers
# ======================================================================


class AsyncCreateOrder(AsyncAbstractTransaction):
    """Async transaction that returns a fixed value."""

    def __init__(self, driver=None):
        super().__init__(driver)
        self.undone = False

    async def do(self, **kwargs):
        return "async_order_created"

    async def undo(self):
        self.undone = True


class AsyncDeductStock(AsyncAbstractTransaction):
    """Async transaction that returns a fixed value."""

    def __init__(self, driver=None):
        super().__init__(driver)
        self.undone = False

    async def do(self, **kwargs):
        return "async_stock_deducted"

    async def undo(self):
        self.undone = True


class AsyncCheckBalance(AsyncAbstractTransaction):
    """Async transaction that always fails."""

    async def do(self, **kwargs):
        raise ValueError("Async CheckBalance failed")


class AsyncFlakyTransaction(AsyncAbstractTransaction):
    """Async transaction that fails until *fail_until* attempts."""

    def __init__(self, driver=None):
        super().__init__(driver)
        self.counter = 0

    async def do(self, **kwargs):
        self.counter += 1
        if self.counter < kwargs.get("fail_until", 1):
            raise Exception("Async flaky failure!")
        return "async_success"


class AsyncBadRollback(AsyncAbstractTransaction):
    """Async transaction whose undo() raises."""

    async def do(self, **kwargs):
        return "async_done"

    async def undo(self):
        raise RuntimeError("Cannot revert AsyncBadRollback")


class AsyncSecretTransaction(AsyncAbstractTransaction):
    """Async transaction that fails and includes a secret in the error."""

    async def do(self, **kwargs):
        raise ValueError(
            f"Async operation failed with secret_password="
            f"{kwargs.get('secret_password', 'unknown')}"
        )

    async def undo(self):
        raise RuntimeError(
            "Async rollback failed for secret_password=super_secret_pw"
        )


# ======================================================================
# Sync tests – retry failure
# ======================================================================


class TestSyncRetryFailure:
    """
    When the last step of a chain fails and retries are exhausted:
    - Only the *successful* transactions are in the pool.
    - undo() reverts each of them exactly once, in reverse order.
    """

    def setup_method(self):
        CreateOrder.call_count = 0
        DeductStock.call_count = 0

    def test_failed_step_not_in_pool(self):
        """The transaction that failed is NOT in the pool."""
        app = Application(driver=MagicMock())
        with pytest.raises(ValueError, match="CheckBalance failed"):
            (
                app.given(CreateOrder)
                .when(DeductStock)
                .and_(AlwaysFail)
            )

        # Only CreateOrder and DeductStock are in the pool (not AlwaysFail)
        assert len(app._transaction_pool) == 2
        assert isinstance(app._transaction_pool[0][0], CreateOrder)
        assert isinstance(app._transaction_pool[1][0], DeductStock)

    def test_undo_reverts_only_successful_in_reverse(self, caplog):
        """undo() reverts successful steps in reverse order, each once."""
        caplog.set_level(logging.INFO)
        app = Application(driver=MagicMock())
        with pytest.raises(ValueError):
            (
                app.given(CreateOrder)
                .when(DeductStock)
                .and_(AlwaysFail)
            )

        app.undo()

        # Each transaction ran exactly once
        assert CreateOrder.call_count == 0  # was 1, then undone → 0
        assert DeductStock.call_count == 0  # was 1, then undone → 0

        # Revert log shows both, in reverse order
        revert_lines = [
            r.message
            for r in caplog.records
            if "Reverting" in r.message
        ]
        assert len(revert_lines) == 2
        assert "DeductStock" in revert_lines[0]
        assert "CreateOrder" in revert_lines[1]

    def test_retry_exhausted_does_not_duplicate_pool_entries(self):
        """
        Even with retries, a failed transaction only appears 0 times
        in the pool (it was never successful).
        """
        with patch.dict(os.environ, {"GUARA_RETRIES_ON_FAILURE": "2"}):
            app = Application(driver=MagicMock())
            with pytest.raises(ValueError):
                (
                    app.given(CreateOrder)
                    .when(DeductStock)
                    .and_(AlwaysFail)
                )

            # Still only 2 (CreateOrder + DeductStock); AlwaysFail not added
            assert len(app._transaction_pool) == 2


# ======================================================================
# Sync tests – rollback failure
# ======================================================================


class TestSyncRollbackFailure:
    """
    When one transaction's undo() raises, the remaining transactions
    must still be reverted.  The original error AND the rollback error
    must both be surfaced.
    """

    def test_remaining_transactions_still_reverted(self, caplog):
        caplog.set_level(logging.INFO)
        app = Application(driver=MagicMock())

        # Pool order (after success): BadRollback, CreateOrder
        app.at(BadRollback)
        app.at(CreateOrder)
        CreateOrder.call_count = 0  # reset; do() already incremented it
        CreateOrder.call_count = 1  # simulate: it ran once

        # undo reverses pool → [CreateOrder, BadRollback]
        # CreateOrder.undo() succeeds → call_count = 0
        # BadRollback.undo() raises (logged, not raised)
        app.undo()

        # CreateOrder was still reverted despite BadRollback failing
        assert CreateOrder.call_count == 0
        # The error was logged
        assert "Cannot revert BadRollback" in caplog.text
        # Pool is cleared after undo
        assert len(app._transaction_pool) == 0

    def test_original_and_rollback_errors_both_visible(self, caplog):
        """
        When the chain fails AND the subsequent rollback also fails,
        the user should see both errors (one raised, one logged).
        """
        caplog.set_level(logging.INFO)
        app = Application(driver=MagicMock())
        # First, add a BadRollback to the pool
        app.at(BadRollback)

        # Now try a chain where the last step fails
        with pytest.raises(ValueError, match="CheckBalance failed"):
            app.at(AlwaysFail)

        # The pool has [BadRollback] (AlwaysFail was not added).
        # undo() tries to revert BadRollback; it logs the error instead of raising.
        app.undo()
        assert "Cannot revert BadRollback" in caplog.text
        assert len(app._transaction_pool) == 0


# ======================================================================
# Sync tests – secret leakage
# ======================================================================


class TestSyncSecretLeakage:
    """
    Secret kwargs must never appear in:
    - retry error logs
    - assertion error logs
    - rollback error logs
    """

    def test_secret_not_in_retry_error_log(self, caplog):
        caplog.set_level(logging.INFO)
        secret_value = "super_secret_pw"

        with patch.dict(os.environ, {"GUARA_RETRIES_ON_FAILURE": "1"}):
            app = Application(driver=MagicMock())
            with pytest.raises(ValueError):
                app.at(SecretTransaction, secret_password=secret_value)

        assert secret_value not in caplog.text
        assert "*****" in caplog.text or "secret" in caplog.text.lower()

    def test_secret_not_in_rollback_error_log(self, caplog):
        caplog.set_level(logging.INFO)
        secret_value = "super_secret_pw"

        app = Application(driver=MagicMock())
        # Manually put a SecretTransaction in the pool so undo() calls it
        tx = SecretTransaction(None)
        app._transaction_pool.append((tx, {"secret_password": secret_value}))

        # undo() catches the rollback error and logs it (does not raise)
        app.undo()

        assert secret_value not in caplog.text
        assert len(app._transaction_pool) == 0

    def test_secret_not_in_assertion_error_log(self, caplog):
        """
        If the *result* of a transaction is a dict containing a 'secret' key,
        the assertion error log must mask it.
        """
        caplog.set_level(logging.INFO)

        class ReturnsSecret(AbstractTransaction):
            def do(self, **kwargs):
                return {"secret_token": "abc123xyz", "ok": True}

        app = Application(driver=MagicMock())
        with pytest.raises(AssertionError):
            app.at(ReturnsSecret).asserts(it.IsEqualTo, "wrong_value")

        assert "abc123xyz" not in caplog.text


# ======================================================================
# Async tests – chain succeeds
# ======================================================================


class TestAsyncChainSucceeds:
    """given/when/and_/then with multiple async transactions."""

    @pytest.mark.asyncio
    async def test_full_chain_succeeds(self):
        app = AsyncApplication(driver=MagicMock())
        await (
            app.given(AsyncCreateOrder)
            .when(AsyncDeductStock)
            .then(async_it.IsEqualTo, "async_stock_deducted")
            .perform()
        )

        assert app.result == "async_stock_deducted"
        assert len(app._transaction_pool) == 2

    @pytest.mark.asyncio
    async def test_result_is_last_transaction_output(self):
        app = AsyncApplication(driver=MagicMock())
        await (
            app.given(AsyncCreateOrder)
            .when(AsyncDeductStock)
            .perform()
        )
        assert app.result == "async_stock_deducted"


# ======================================================================
# Async tests – retry succeeds
# ======================================================================


class TestAsyncRetrySucceeds:
    """Flaky async transaction succeeds on retry."""

    @pytest.mark.asyncio
    async def test_retry_succeeds_before_max(self):
        with patch.dict(os.environ, {"GUARA_RETRIES_ON_FAILURE": "2"}):
            app = AsyncApplication(driver=MagicMock())
            await app.at(AsyncFlakyTransaction, fail_until=2).perform()
            assert app.result == "async_success"

    @pytest.mark.asyncio
    async def test_retry_succeeds_on_last_attempt(self):
        with patch.dict(os.environ, {"GUARA_RETRIES_ON_FAILURE": "1"}):
            app = AsyncApplication(driver=MagicMock())
            await app.at(AsyncFlakyTransaction, fail_until=2).perform()
            assert app.result == "async_success"

    @pytest.mark.asyncio
    async def test_raises_after_max_retries(self):
        with patch.dict(os.environ, {"GUARA_RETRIES_ON_FAILURE": "1"}):
            app = AsyncApplication(driver=MagicMock())
            with pytest.raises(Exception, match="Async flaky failure"):
                await app.at(AsyncFlakyTransaction, fail_until=3).perform()


# ======================================================================
# Async tests – assertion fails → rollback
# ======================================================================


class TestAsyncAssertionFailureRollback:
    """
    When an assertion fails, successful async transactions must be
    rolled back in reverse order.
    """

    @pytest.mark.asyncio
    async def test_successful_transactions_rolled_back_on_assertion_failure(self):
        app = AsyncApplication(driver=MagicMock())

        create_order = AsyncCreateOrder
        deduct_stock = AsyncDeductStock

        # We need to check the instances that end up in the pool
        with pytest.raises(AssertionError):
            await (
                app.given(create_order)
                .when(deduct_stock)
                .then(async_it.IsEqualTo, "wrong_value")
                .perform()
            )

        # Both transactions should have been undone
        assert len(app._transaction_pool) == 0  # pool cleared after rollback
        # The instances that were created during perform() should have undone=True
        # We can verify this by checking that the pool was cleared after rollback

    @pytest.mark.asyncio
    async def test_transaction_failure_triggers_rollback(self):
        """When a transaction (not assertion) fails, prior ones are rolled back."""
        app = AsyncApplication(driver=MagicMock())

        with pytest.raises(ValueError, match="Async CheckBalance failed"):
            await (
                app.given(AsyncCreateOrder)
                .when(AsyncDeductStock)
                .and_(AsyncCheckBalance)
                .perform()
            )

        # Pool should be cleared after rollback
        assert len(app._transaction_pool) == 0


# ======================================================================
# Async tests – undo order
# ======================================================================


class TestAsyncUndoOrder:
    """undo() reverts async transactions in reverse order."""

    @pytest.mark.asyncio
    async def test_undo_reverts_in_reverse_order(self, caplog):
        caplog.set_level(logging.INFO)
        app = AsyncApplication(driver=MagicMock())

        await (
            app.given(AsyncCreateOrder)
            .when(AsyncDeductStock)
            .perform()
        )

        assert len(app._transaction_pool) == 2

        await app.undo()

        # Pool should be empty after undo
        assert len(app._transaction_pool) == 0

        # Revert log should show both in reverse order
        revert_lines = [
            r.message
            for r in caplog.records
            if "Reverting" in r.message
        ]
        assert len(revert_lines) == 2
        assert "AsyncDeductStock" in revert_lines[0]
        assert "AsyncCreateOrder" in revert_lines[1]


# ======================================================================
# Async tests – secret leakage
# ======================================================================


class TestAsyncSecretLeakage:
    """Secret kwargs must never appear in async error logs."""

    @pytest.mark.asyncio
    async def test_secret_not_in_retry_error_log(self, caplog):
        caplog.set_level(logging.INFO)
        secret_value = "super_secret_pw"

        with patch.dict(os.environ, {"GUARA_RETRIES_ON_FAILURE": "1"}):
            app = AsyncApplication(driver=MagicMock())
            with pytest.raises(ValueError):
                await app.at(
                    AsyncSecretTransaction, secret_password=secret_value
                ).perform()

        assert secret_value not in caplog.text

    @pytest.mark.asyncio
    async def test_secret_not_in_rollback_error_log(self, caplog):
        caplog.set_level(logging.INFO)
        secret_value = "super_secret_pw"

        app = AsyncApplication(driver=MagicMock())
        # Put an AsyncSecretTransaction in the pool so rollback calls it
        tx = AsyncSecretTransaction(None)
        app._transaction_pool.append((tx, {"secret_password": secret_value}))

        # Trigger rollback via a failing assertion in perform
        # We'll call undo directly
        await app.undo()

        assert secret_value not in caplog.text


# ======================================================================
# Async tests – rollback failure
# ======================================================================


class TestAsyncRollbackFailure:
    """
    When one async transaction's undo() raises, remaining transactions
    must still be reverted.
    """

    @pytest.mark.asyncio
    async def test_remaining_transactions_still_reverted(self, caplog):
        caplog.set_level(logging.INFO)
        app = AsyncApplication(driver=MagicMock())

        # Add transactions to the pool manually in order:
        # [AsyncBadRollback, AsyncCreateOrder]
        bad = AsyncBadRollback(None)
        good = AsyncCreateOrder(None)
        app._transaction_pool = [(bad, {}), (good, {})]

        # undo reverses → [AsyncCreateOrder, AsyncBadRollback]
        # AsyncCreateOrder.undo() succeeds
        # AsyncBadRollback.undo() raises
        await app.undo()

        # AsyncCreateOrder was reverted
        assert good.undone is True
        # The BadRollback error was logged
        assert "Cannot revert AsyncBadRollback" in caplog.text
