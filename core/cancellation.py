from contextvars import ContextVar
from dataclasses import dataclass, field
import threading
import uuid


@dataclass
class CommandCancellation:
    command_id: str = field(default_factory=lambda: uuid.uuid4().hex)
    event: threading.Event = field(default_factory=threading.Event)
    active: bool = True

    @property
    def cancelled(self):
        return self.event.is_set()

    def cancel(self):
        if self.active:
            self.event.set()


_current_cancellation = ContextVar(
    "flow_current_cancellation",
    default=None,
)
_cancellation_lock = threading.Lock()
_global_current = None


def begin_command(cancellation=None):
    global _global_current

    context = (
        cancellation
        if isinstance(cancellation, CommandCancellation)
        else CommandCancellation()
    )
    context.active = True

    _current_cancellation.set(context)

    with _cancellation_lock:
        _global_current = context

    return context


def finish_command(cancellation):
    global _global_current

    if not isinstance(cancellation, CommandCancellation):
        return

    cancellation.active = False

    with _cancellation_lock:
        if _global_current is cancellation:
            _global_current = None

    _current_cancellation.set(None)


def current_cancellation():
    context = _current_cancellation.get()

    if context is not None:
        return context

    with _cancellation_lock:
        return _global_current


def cancel_current_command():
    with _cancellation_lock:
        context = _global_current

    if context is not None and context.active:
        context.cancel()
        return context.command_id

    return None


def is_cancelled(cancellation=None):
    context = (
        cancellation
        if isinstance(cancellation, CommandCancellation)
        else current_cancellation()
    )
    return context is not None and context.cancelled


def wait_for(cancellation, timeout):
    if not isinstance(cancellation, CommandCancellation):
        cancellation = current_cancellation()

    if cancellation is None:
        return False

    cancellation.event.wait(timeout)
    return cancellation.cancelled
