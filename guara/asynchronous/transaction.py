# Copyright (C) 2025 Guara - All Rights Reserved
# You may use, distribute and modify this code under the
# terms of the MIT license.
# Visit: https://github.com/douglasdcm/guara

"""
The module that has all of the transactions.
"""

from typing import Any, List, Dict, Union
from guara.asynchronous.it import IAssertion
from guara.asynchronous.abstract_transaction import AbstractTransaction
from guara.utils import get_transaction_info, get_retries_on_failure, filter_secret_value, _scrub_secrets_from_message
from logging import getLogger, Logger

LOGGER: Logger = getLogger(__name__)

_STEP_TRANSACTION = "transaction"
_STEP_ASSERTION = "assertion"


class Application:
    """
    The runner of the automation.
    """

    def __init__(self, driver: Any = None):
        """
        Initializing the application with a driver.

        Args:
            driver: (Any): It is a driver that is used to interact with the system being under test.
        """
        self._driver: Any = driver
        """
        It is the driver that has a transaction.
        """
        self._result: Any = None
        """
        It is the result data of the last transaction.
        """
        self._transaction_pool: List[AbstractTransaction] = []
        """
        Stores all successfully completed transactions (for rollback).
        """
        self._steps: List[Dict[str, Any]] = []
        """
        The list of pending step descriptors (transactions + assertions)
        that will be executed when ``perform()`` is called.
        """

    @property
    def result(self) -> Any:
        """
        It is the result data of the last transaction.
        """
        return self._result

    # ------------------------------------------------------------------
    # Transaction registration (lazy – nothing is executed until perform)
    # ------------------------------------------------------------------

    def at(self, transaction: AbstractTransaction, **kwargs: Dict[str, Any]) -> "Application":
        """
        Registers a transaction to be executed when ``perform()`` is called.

        Args:
            transaction: (AbstractTransaction): The web transaction handler.
            kwargs: (dict): It contains all the necessary data and parameters for the transaction.

        Returns:
            (Application)
        """
        self._steps.append({
            "type": _STEP_TRANSACTION,
            "transaction_cls": transaction,
            "kwargs": kwargs,
        })
        return self

    def given(self, transaction: AbstractTransaction, **kwargs: Dict[str, Any]) -> "Application":
        """
        Same as the ``at`` method. Introduced for better readability.

        Performs a transaction.

        Args:
            transaction: (AbstractTransaction): The web transaction handler.
            kwargs: (dict): It contains all the necessary data and parameters for the transaction.

        Returns:
            (Application)
        """
        return self.at(transaction, **kwargs)

    def when(self, transaction: AbstractTransaction, **kwargs: Dict[str, Any]) -> "Application":
        """
        Same as the ``at`` method. Introduced for better readability.

        Performs a transaction.

        Args:
            transaction: (AbstractTransaction): The web transaction handler.
            kwargs: (dict): It contains all the necessary data and parameters for the transaction.

        Returns:
            (Application)
        """
        return self.at(transaction, **kwargs)

    def and_(self, transaction: AbstractTransaction, **kwargs: Dict[str, Any]) -> "Application":
        """
        Same as the ``at`` method. Introduced for better readability.

        Performs a transaction.

        Args:
            transaction: (AbstractTransaction): The web transaction handler.
            kwargs: (dict): It contains all the necessary data and parameters for the transaction.

        Returns:
            (Application)
        """
        return self.at(transaction, **kwargs)

    def so(self, transaction: AbstractTransaction, **kwargs: Dict[str, Any]) -> "Application":
        """
        Same as the ``at`` method. Introduced for better readability of transactions that
        represent post conditions. Performs a transaction.

        Example:
            given(HasStock).when(SellProduct).so(StockDecreased).perform()

        Args:
            transaction: (AbstractTransaction): The web transaction handler.
            kwargs: (dict): It contains all the necessary data and parameters for the transaction.

        Returns:
            (Application)
        """
        return self.at(transaction, **kwargs)

    def execute(self, transaction: AbstractTransaction, **kwargs: Dict[str, Any]) -> "Application":
        """
        Same as the ``at`` method. Introduced for better readability.

        Performs a transaction.

        Args:
            transaction: (AbstractTransaction): The web transaction handler.
            kwargs: (dict): It contains all the necessary data and parameters for the transaction.

        Returns:
            (Application)
        """
        return self.at(transaction, **kwargs)

    # ------------------------------------------------------------------
    # Assertion registration
    # ------------------------------------------------------------------

    def asserts(self, it: IAssertion, expected: Any = None) -> "Application":
        """
        Registers an assertion to be executed when ``perform()`` is called.

        Args:
            it: (IAssertion): The interface of the Assertion.
            expected: (Any): The expected data.

        Returns:
            (Application)
        """
        self._steps.append({
            "type": _STEP_ASSERTION,
            "assertion_cls": it,
            "expected": expected,
        })
        return self

    def expects(self, it: IAssertion, expected: Any = None) -> "Application":
        """
        Same as ``asserts``.

        Args:
            it: (IAssertion): The interface of the Assertion.
            expected: (Any): The expected data.

        Returns:
            (Application)
        """
        return self.asserts(it, expected)

    def then(self, it: IAssertion, expected: Any = None) -> "Application":
        """
        Same as ``asserts``.

        Args:
            it: (IAssertion): The interface of the Assertion.
            expected: (Any): The expected data.

        Returns:
            (Application)
        """
        return self.asserts(it, expected)

    # ------------------------------------------------------------------
    # Execution
    # ------------------------------------------------------------------

    async def perform(self) -> "Application":
        """
        Executes all registered steps (transactions and assertions) in order.

        On a transaction failure the already-successful transactions are
        automatically rolled back in reverse order.

        Returns:
            (Application)

        Raises:
            Exception: re-raises the first unhandled exception from a step.
        """
        try:
            for step in self._steps:
                if step["type"] == _STEP_TRANSACTION:
                    await self._run_transaction(step)
                elif step["type"] == _STEP_ASSERTION:
                    await self._run_assertion(step)
        except Exception:
            await self._rollback()
            self._transaction_pool.clear()
            raise
        finally:
            self._steps.clear()
        return self

    # ------------------------------------------------------------------
    # Rollback
    # ------------------------------------------------------------------

    async def _rollback(self):
        """
        Reverts all successfully completed transactions in reverse order.
        Errors during individual undos are logged but do not prevent the
        remaining transactions from being reverted.
        """
        for entry in reversed(self._transaction_pool):
            if isinstance(entry, tuple):
                transaction, tx_kwargs = entry
            else:
                transaction, tx_kwargs = entry, {}
            try:
                LOGGER.info(f"Reverting transaction '{transaction.__name__}'")
                await transaction.revert_action()
            except Exception as e:
                error_message = _scrub_secrets_from_message(str(e), tx_kwargs)
                LOGGER.error(
                    f"Error reverting transaction '{transaction.__name__}': "
                    f"{filter_secret_value(error_message)}"
                )

    async def undo(self) -> "Application":
        """
        Reverts the actions performed by the transactions in reverse order.

        Returns:
            (Application)
        """
        await self._rollback()
        self._transaction_pool.clear()
        return self

    # ------------------------------------------------------------------
    # Internal step runners
    # ------------------------------------------------------------------

    async def _run_transaction(self, step: Dict[str, Any]):
        """
        Instantiates and executes a single transaction, with retries.

        Only successful transactions are appended to the pool.
        """
        transaction_cls = step["transaction_cls"]
        kwargs = step["kwargs"]

        transaction = transaction_cls(self._driver)
        transaction_info = get_transaction_info(transaction)

        LOGGER.info(f"Running transaction '{transaction_info}'")
        for key, value in kwargs.items():
            if "secret" in key.lower():
                value = "*****"
            LOGGER.info(f" with parameter '{key}' set to '{value}'")

        retries_on_failure = get_retries_on_failure()
        exception: Exception = None
        retries: int = -1
        while retries < retries_on_failure:
            try:
                self._result = await transaction.act(**kwargs)
                self._transaction_pool.append((transaction, kwargs))
                return
            except Exception as e:
                retries += 1
                error_message = _scrub_secrets_from_message(str(e), kwargs)
                LOGGER.error(
                    f"Transaction '{transaction_info}' failed on attempt {retries + 1}"
                    f"/{retries_on_failure + 1}: {error_message}"
                )
                exception = e

        raise exception

    async def _run_assertion(self, step: Dict[str, Any]):
        """
        Instantiates and runs a single assertion against the latest result.
        """
        assertion = step["assertion_cls"]()
        expected = step["expected"]

        LOGGER.info(f"Asserting '{assertion.__class__.__name__}'")
        LOGGER.info(f" Actual  : {filter_secret_value(self._result)}")
        LOGGER.info(f" Expected: {filter_secret_value(expected)}")

        try:
            await assertion.asserts(self, expected)
        except Exception as e:
            LOGGER.error(f" Actual  : {filter_secret_value(self._result)}")
            LOGGER.error(f" Expected: {filter_secret_value(expected)}")
            LOGGER.exception(str(e))
            raise
