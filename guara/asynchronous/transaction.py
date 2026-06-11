# Copyright (C) 2025 Guara - All Rights Reserved
# You may use, distribute and modify this code under the
# terms of the MIT license.
# Visit: https://github.com/douglasdcm/guara

"""
The module that has all of the transactions.
"""

from typing import Any, List, Dict
from guara.asynchronous.it import IAssertion
from guara.utils import get_transaction_info, get_retries_on_failure, mask_kwargs
from logging import getLogger, Logger
from guara.asynchronous.abstract_transaction import AbstractTransaction

LOGGER: Logger = getLogger(__name__)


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
        self._steps: List[Dict[str, Any]] = []
        """
        The list of steps (transactions and assertions) to be performed.
        """
        self._transaction_pool: List[AbstractTransaction] = []
        """
        Stores all successfully executed transactions for undo support.
        """
        self._TRANSACTION: str = "transaction"
        """
        Transaction header
        """
        self._ASSERTION: str = "assertion"
        """
        Assertion header
        """

    @property
    def result(self) -> Any:
        """
        It is the result data of the last transaction.
        """
        return self._result

    def at(self, transaction: AbstractTransaction, **kwargs: Dict[str, Any]) -> "Application":
        """
        Executing each transaction.

        Args:
            transaction: (AbstractTransaction): The web transaction handler.
            kwargs: (dict): It contains all the necessary data and parameters for the transaction.

        Returns:
            (Application)
        """
        instance = transaction(self._driver)
        self._steps.append(
            {
                "type": self._TRANSACTION,
                "instance": instance,
                "kwargs": kwargs,
                "name": get_transaction_info(instance),
            }
        )
        return self

    def given(self, transaction: AbstractTransaction, **kwargs: Dict[str, Any]) -> "Application":
        """
        Same as the `at` method. Introduced for better readability.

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
        Same as the `at` method. Introduced for better readability.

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
        Same as the `at` method. Introduced for better readability.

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
        Same as the `at` method. Introduced for better readability of transactions that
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

    def asserts(self, it: IAssertion, expected: Any) -> "Application":
        """
        Asserting the data that is performed by the transaction
        against its expected value.

        Args:
            it: (IAssertion): The interface of the Assertion.
            expected: (Any): The expected data.

        Returns:
            (Application)
        """
        self._steps.append(
            {
                "type": self._ASSERTION,
                "assertion": it(),
                "expected": expected,
            }
        )
        return self

    def then(self, it: IAssertion, expected: Any) -> "Application":
        """
        Asserting the data that is performed by the transaction
        against its expected value.

        Args:
            it: (IAssertion): The interface of the Assertion.
            expected: (Any): The expected data.

        Returns:
            (Application)
        """
        return self.asserts(it, expected)

    async def perform(self) -> "Application":
        """
        Executing all of the steps.

        Returns:
            (Application)
        """
        try:
            for step in self._steps:
                if step["type"] == self._TRANSACTION:
                    await self._run_transaction(step)
                elif step["type"] == self._ASSERTION:
                    await self._run_assertion(step)
        finally:
            self._steps.clear()
        return self

    async def _run_transaction(self, step: Dict[str, Any]) -> None:
        instance: AbstractTransaction = step["instance"]
        kwargs: Dict[str, Any] = step["kwargs"]
        name: str = step["name"]
        safe_kwargs: Dict[str, Any] = mask_kwargs(kwargs)

        LOGGER.info(f"Running transaction '{name}'")
        for key, value in safe_kwargs.items():
            LOGGER.info(f" with parameter '{key}' set to '{value}'")

        retries_on_failure = get_retries_on_failure()
        exception: Exception = None
        retries: int = -1
        while retries < retries_on_failure:
            try:
                self._result = await instance.do(**kwargs)
                self._transaction_pool.append(instance)
                return
            except Exception as e:
                LOGGER.error(f"Transaction '{name}' failed on attempt {retries + 1}")
                LOGGER.error(str(e))
                retries += 1
                exception = e

        raise exception

    async def _run_assertion(self, step: Dict[str, Any]) -> None:
        assertion: IAssertion = step["assertion"]
        expected: Any = step["expected"]
        LOGGER.info(f"Asserting '{assertion.__name__}'")
        LOGGER.info(f" Actual  : {self._result}")
        LOGGER.info(f" Expected: {expected}")
        await assertion.validates(self, expected)

    async def undo(self):
        """
        Reverts the actions performed by the `do` method when applicable

        Returns:
            (Application)
        """
        self._transaction_pool.reverse()
        for transaction in self._transaction_pool:
            LOGGER.info(f"Reverting transaction '{transaction.__name__}'")
            try:
                await transaction.revert_action()
            except Exception as e:
                LOGGER.error(f"Rollback failed for '{transaction.__name__}': {e}")
        return self
