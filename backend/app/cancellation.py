"""
DocSync - Step 19b: stopping a run.

The Stop button adds the run id to a 'stop requested' set.
Every agent progress message goes through service.record(), which calls check():
if a stop was requested, RunCancelled is raised and the pipeline unwinds.
"""
import threading


class RunCancelled(BaseException):
    """Raised inside the pipeline when the user presses Stop.

    BaseException (not Exception) on purpose: the agents catch Exception so one bad
    file or one failed LLM call doesn't kill the run - a Stop must NOT be swallowed
    like that. (Ctrl+C / KeyboardInterrupt works the same way.)"""


_requested: set[int] = set()
_lock = threading.Lock()


def request(run_id: int):
    """Mark a run to be stopped."""
    with _lock:
        _requested.add(run_id)


def is_requested(run_id: int) -> bool:
    with _lock:
        return run_id in _requested


def clear(run_id: int):
    """Forget the stop request (the run has ended)."""
    with _lock:
        _requested.discard(run_id)


def check(run_id: int):
    """Called between pipeline steps. Raises RunCancelled if a stop was requested."""
    if is_requested(run_id):
        raise RunCancelled(f"Run {run_id} stopped by user")