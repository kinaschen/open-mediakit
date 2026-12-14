"""Cooperative cancellation and byte progress for explicit setup operations."""
from contextlib import contextmanager
from contextvars import ContextVar

_current = ContextVar("preparation", default=None)


class PreparationCancelled(RuntimeError):
    pass


def check_cancelled():
    context = _current.get()
    if context and context[0].is_set():
        raise PreparationCancelled("准备已取消，已下载的部分会保留")


def transfer(value):
    check_cancelled()
    context = _current.get()
    if context:
        context[1](value)


@contextmanager
def preparing(event, on_transfer):
    token = _current.set((event, on_transfer))
    try:
        yield
    finally:
        _current.reset(token)
