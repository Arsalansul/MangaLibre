"""The one thing about the allocator that cannot be checked by reading code.

`configure_allocator` calls into whatever libc the image happens to ship, and
it is written to survive an image that has no `mallopt`. That survival is
exactly what would hide the day somebody changes the base image: the call
would go quiet, the process would go back to holding 660 MiB it does not need,
and nothing anywhere would say so.

So the case that matters is not that the function is careful. It is that in
the image this suite runs in -- the same image the backend runs in -- the call
really lands.

What is deliberately not tested: that `M_MMAP_THRESHOLD` is the right number.
glibc's `mallopt` has no default branch and answers 1 for a parameter it has
never heard of, so nothing observable from here separates the right constant
from a typo. Measured, not assumed: `mallopt(-99, 1)` returns 1 in this image.
"""

from unittest.mock import MagicMock, patch

from app.core.allocator import MMAP_THRESHOLD_BYTES, configure_allocator


def test_the_image_this_runs_in_has_the_libc_the_memory_argument_assumes():
    """The drift guard, and the whole reason this file exists.

    `Dockerfile` says `python:3.12-slim`, which is Debian and therefore glibc.
    Nothing stops that line becoming `alpine` in a commit about something else
    entirely, and musl has no `mallopt` -- the memory fix would evaporate with
    no symptom in any log an operator reads by choice.
    """
    assert configure_allocator() is True


def test_an_image_without_mallopt_still_boots():
    """Not fatal, on purpose.

    This is a memory optimisation, not a precondition. A container that cannot
    freeze the threshold should start and serve readers holding more memory,
    not refuse to start at all -- the operator finds out from the warning.
    """
    with patch("app.core.allocator.ctypes.CDLL", side_effect=OSError):
        assert configure_allocator() is False


def test_a_refused_call_is_reported_rather_than_assumed_to_have_worked():
    """glibc answers 0 when it declines, and the answer has to be read.

    Not for the parameter number -- see the module docstring, it does not
    catch that -- but for a value glibc will not accept. An unchecked call
    would leave `docs/tech-debt.md`'s re-measurement procedure taking its
    numbers off a process that never got the allocator it thinks it has.
    """
    libc = MagicMock()
    libc.mallopt.return_value = 0
    with patch("app.core.allocator.ctypes.CDLL", return_value=libc):
        assert configure_allocator() is False

    libc.mallopt.assert_called_once_with(-3, MMAP_THRESHOLD_BYTES)


def test_the_threshold_sits_between_the_body_sizes_it_has_to_separate():
    """Both bounds, because either one alone is a value with no argument.

    Under the typical 200-500 KiB page body there is nothing left on the arena
    to reclaim and every image pays a page fault it does not need; over
    `MAX_IMAGE_BYTES` there is no ratchet left to stop, because every body is
    below the threshold and back on the arena where this started.
    """
    from app.services.mwx_transport import MAX_IMAGE_BYTES

    assert MMAP_THRESHOLD_BYTES > 500 * 1024
    assert MMAP_THRESHOLD_BYTES < MAX_IMAGE_BYTES
