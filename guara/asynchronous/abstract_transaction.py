# Copyright (C) 2025 Guara - All Rights Reserved
# You may use, distribute and modify this code under the
# terms of the MIT license.
# Visit: https://github.com/douglasdcm/guara

"""
It is the module where the interface of the transaction will
handle web transactions in an automated browser.
"""

from typing import Any, NoReturn, Union, Dict
from logging import getLogger, Logger
from guara.utils import is_dry_run


LOGGER: Logger = getLogger(__name__)


class AbstractTransaction:
    """
    It will handle web transactions in an automated browser.
    """

    @property
    def __name__(self) -> property:
        """
        The name of the transaction being implemented.

        Returns:
            (str) The name of the transaction being implemented.
        """
        return self.__class__.__name__

    def __init__(self, driver: Any = None):
        """
        Initializing the transaction which will allow it to interact
        with the driver.

        Args:
            driver: (Any): It is the driver that controls a user-interface.
        """
        self._driver: Any = driver

    async def do(self, **kwargs: Dict[str, Any]) -> Union[Any, NoReturn]:
        """
        It performs a specific transaction

        Args:
            kwargs: (dict): It contains all the necessary data and parameters for the transaction.

        Returns:
            (Any | NoReturn)

        Raises:
            NotImplementedError: The method is not implemented in the subclass.
        """
        raise NotImplementedError

    async def act(self, **kwargs: Dict[str, Any]) -> Union[Any, NoReturn]:
        """
        Executes ``do()`` unless dry-run mode is enabled.

        Args:
            kwargs: (dict): It contains all the necessary data and parameters for the transaction.

        Returns:
            (Any | NoReturn)
        """
        if is_dry_run():
            return None
        return await self.do(**kwargs)

    async def undo(self):
        """
        Reverts the actions performed by the method ``do``

        Returns:
            (NoReturn)
        """
        LOGGER.info(" Nothing to revert")

    async def revert_action(self) -> NoReturn:
        """
        Executes ``undo()`` unless dry-run mode is enabled.

        Returns:
            (NoReturn)
        """
        if is_dry_run():
            return
        return await self.undo()
