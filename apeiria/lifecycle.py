"""Join owner work before propagating or swallowing caller cancellation."""

import asyncio


async def settle[T](task: asyncio.Future[T]) -> T:
    """Finish owned work, then propagate any cancellation observed while waiting.

    Args:
        task: Owner task or future whose lifetime outlives its waiter.

    Returns:
        The completed task result.

    Raises:
        asyncio.CancelledError: If the waiter was cancelled before completion.
    """
    cancelled = False
    while not task.done():
        try:
            await asyncio.shield(task)
        except asyncio.CancelledError:
            cancelled = True
    result = task.result()
    if cancelled:
        raise asyncio.CancelledError
    return result


async def drain[T](task: asyncio.Future[T]) -> T:
    """Finish owned work while deliberately ignoring cancellation of its waiter.

    Args:
        task: Owner task or future whose lifetime outlives its waiter.

    Returns:
        The completed task result.
    """
    while not task.done():
        try:
            await asyncio.shield(task)
        except asyncio.CancelledError:
            continue
    return task.result()
