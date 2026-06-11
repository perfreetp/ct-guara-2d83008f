# Fix: Retry Double-Rollback, Secret Leakage, and Sync/Async Parity

## Context

The user is writing chained BDD-style scenarios (`given→when→and_→asserts`) for business flows like "create order → deduct stock → check balance". Three categories of bugs make production debugging painful:

1. **Double rollback**: `_transaction_pool` appends happen *before* `act()` succeeds. If a transaction fails and is retried, the (partially-applied) instance is already in the pool. A subsequent `undo()` reverts it even though it never fully completed, or reverts a retried transaction's side-effects multiple times.
2. **Secret leakage**: `at()` filters `"secret"` only in the normal-info log. The exception log (`LOGGER.exception(str(e))`), assertion error logs, and any rollback errors print raw values — including kwargs that may carry passwords/tokens.
3. **Sync/async divergence**: The async `Application` has no retry, no undo/rollback, no secret filtering on error paths, and stores `self._kwargs` / `self._transaction_name` as single instance vars (so the *last* `at()` call's kwargs overwrite all previous ones in the log output of `perform()`).

## Bug Analysis (from reading the source)

### Sync `Application.at()` (`guara/transaction.py`)
- Line 75: `self._transaction_pool.append(self._transaction)` runs BEFORE the retry loop → failed transactions end up in the pool.
- Line 91: `LOGGER.error(...)` and `LOGGER.exception(str(e))` print the raw exception, which may contain kwargs with secrets.
- The `asserts()` method in `IAssertion.validates()` (`guara/assertion.py` L60-64) logs `actual` and `expected` without filtering.

### Async `Application` (`guara/asynchronous/transaction.py`)
- `at()` eagerly creates the coroutine via `self.__transaction.do(**kwargs)` — consumed on first await, cannot be retried.
- `self._kwargs` and `self._transaction_name` are instance-level → overwritten by each `at()` call → `perform()` logs the *last* kwargs for *every* step.
- No `undo()` method at all; no rollback on failure.
- No retry logic.
- `AbstractTransaction` has no `undo()` / `revert_action()`.
- `IAssertion.validates()` (`guara/asynchronous/it.py` L65) logs `actual.result` unfiltered.

## Changes

### 1. `guara/utils.py` — add secret-filtering helper
```python
def filter_secret_value(value):
    """Best-effort scrub: mask dict values whose key contains 'secret'."""
    if isinstance(value, dict):
        return {k: ("*****" if "secret" in k.lower() else v) for k, v in value.items()}
    return value
```

### 2. `guara/abstract_transaction.py` — no changes needed
The sync base already has `undo()` and `revert_action()`.

### 3. `guara/transaction.py` (sync `Application`)
- **Pool append**: move `self._transaction_pool.append(...)` to AFTER `act()` succeeds.
- **Retry error logs**: wrap `str(e)` with `filter_secret_value` / key-based masking for the transaction's kwargs.
- **Rollback safety**: no change to `undo()` itself — but because only successful transactions are in the pool, each is rolled back exactly once in reverse order.

### 4. `guara/assertion.py` (sync `IAssertion.validates()`)
- Apply `filter_secret_value()` to `actual` and `expected` in both info and error log paths.

### 5. `guara/asynchronous/abstract_transaction.py`
- Add `async def undo()` (default: log "Nothing to revert").
- Add `async def revert_action()` that checks dry_run then awaits `undo()`.

### 6. `guara/asynchronous/transaction.py` (async `Application`) — full rework
- `at()` becomes lazy: stores `{class, kwargs, name}` dict in `self._steps`, does NOT create the coroutine.
- Add `given()`, `expects()`, `so()`, `execute()` aliases (parity with sync).
- `asserts()` stores `{assertion_cls, expected}` without creating a coroutine.
- `perform()` iterates `_steps`, instantiates each transaction, awaits `do()` with retry+rollback (mirroring sync logic), filters secrets in all log paths.
- Add `undo()` / `_rollback()` that reverts the `_transaction_pool` in reverse order.
- Clear `_steps` after `perform()` completes.

### 7. `guara/asynchronous/it.py` (async `IAssertion.validates()`)
- Apply `filter_secret_value()` to `actual.result` and `expected` in the error log.

### 8. New test file: `tests/unit_test/test_retry_rollback.py`
Cover these scenarios for both sync and async:

| # | Scenario | What it proves |
|---|----------|----------------|
| 1 | Retry failure: chain of 3 steps, last step fails and exhausts retries | Only first 2 (successful) transactions are in the pool; `undo()` reverts exactly those 2 in reverse order |
| 2 | Rollback failure: one transaction's `undo()` raises | Remaining transactions still get reverted; original exception + rollback error are both raised |
| 3 | Secret in retry error log | `"super_secret_pw"` does NOT appear in `caplog.text` even when the transaction fails and retries |
| 4 | Secret in rollback error log | Secret kwarg is masked even when rollback itself fails |
| 5 | Async chain succeeds | `given→when→and_→then→perform()` works with multiple async transactions |
| 6 | Async retry succeeds after failure | Flaky async transaction succeeds on retry with `GUARA_RETRIES_ON_FAILURE` |
| 7 | Async assertion fails → rollback | Successful async transactions are rolled back in reverse order when assertion fails |
| 8 | Async undo order | Async transactions are reverted in reverse order |

## Backward Compatibility
- All existing public APIs (`given/when/and_/so/execute/at/asserts/expects/then/undo/result/perform`) keep their signatures.
- The natural-language test (`tests/integration/test_natural_language.py`) and all existing unit tests must continue to pass unchanged.
- The sync `Application` still eagerly executes in `at()` (only the pool-append timing changes).
- The async `Application` still defers execution to `perform()` (only the storage mechanism changes from coroutine list to step-metadata list).

## Execution Order
1. `guara/utils.py` — add helper
2. `guara/transaction.py` — fix pool + secret filtering
3. `guara/assertion.py` — filter secrets in logs
4. `guara/asynchronous/abstract_transaction.py` — add undo/revert
5. `guara/asynchronous/transaction.py` — full rework
6. `guara/asynchronous/it.py` — filter secrets
7. `tests/unit_test/test_retry_rollback.py` — new tests
8. Run full test suite to confirm no regressions
