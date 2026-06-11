# Copyright (C) 2025 Guara - All Rights Reserved
# You may use, distribute and modify this code under the
# terms of the MIT license.
# Visit: https://github.com/douglasdcm/guara

"""
The module to be used to retrieve the information of the
transaction.
"""
import os
from typing import Any
from logging import getLogger, Logger

LOGGER: Logger = getLogger(__name__)


def is_dry_run():
    result = os.getenv("GUARA_DRY_RUN", "false").lower() == "true"
    if result:
        LOGGER.warning(
            f"GUARA_DRY_RUN: {result}. Dry run is enabled. No action was taken on drivers."
        )
    return result


def get_retries_on_failure() -> int:
    try:
        # Get the value, default to "0" if not found
        raw_value = os.getenv("GUARA_RETRIES_ON_FAILURE", "0")
        result = int(raw_value)

        if result > 0:
            LOGGER.warning(
                f"GUARA_RETRIES_ON_FAILURE: {result}. Transactions will be retried on failure."
            )
            return result

        # If it's 0 or negative, we treat it as "no retries"
        return 0

    except (ValueError, TypeError):
        # If user entered "abc", log an error and default to 0 so the test can still run
        LOGGER.warning(
            f"Invalid GUARA_RETRIES_ON_FAILURE value: '{os.getenv('GUARA_RETRIES_ON_FAILURE')}'."
            " Expected an integer. Defaulting to 0."
        )
        return 0


def get_transaction_info(transaction: Any) -> str:
    """
    Retrieving the information of a transaction.

    Args:
        transaction: Any: The transaction object.

    Returns:
        string
    """
    return f"{transaction.__name__}"


def filter_secret_value(value: Any) -> Any:
    """
    Best-effort scrub: mask dict values whose key contains 'secret'.

    This is used to prevent sensitive data from leaking into log
    output (assertion logs, retry logs, rollback errors).

    Args:
        value: (Any): The value to be filtered.

    Returns:
        (Any) The filtered value with secrets masked.
    """
    if isinstance(value, dict):
        return {
            k: ("*****" if "secret" in k.lower() else v)
            for k, v in value.items()
        }
    return value


def _scrub_secrets_from_message(message: str, kwargs: dict) -> str:
    """
    Replace known secret kwarg values in an error/log message with a
    mask.  Only kwargs whose key contains 'secret' are considered.

    Args:
        message: (str): The message to scrub.
        kwargs: (dict): The kwargs that may contain secret values.

    Returns:
        (str) The message with secret values replaced by '*****'.
    """
    for key, value in kwargs.items():
        if "secret" in key.lower() and value:
            message = message.replace(str(value), "*****")
    return message
