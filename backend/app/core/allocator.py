"""What glibc is allowed to keep when this process frees a page image.

Most of this process's resident memory was never live data. glibc serves an
allocation larger than its mmap threshold with `mmap` and hands it back to the
kernel on free; anything smaller comes off the allocating thread's arena and
stays there. The threshold starts at 128 KiB, but it is *dynamic*: freeing a
chunk that `mmap` served raises it to that chunk's size, up to 32 MiB.

`mwx_transport` copies an image body -- up to `MAX_IMAGE_BYTES`, 20 MiB -- on a
worker thread. The first few large bodies ratchet the threshold past every page
image these sources will ever serve, and from then on nothing goes back to the
kernel. Retention becomes the sum over threads of each thread's own high-water
mark, because arenas are not shared, which is how a 48-worker pool came to hold
660 MiB of this process's 772.

`mallopt(M_MMAP_THRESHOLD, ...)` sets the threshold and, as the side effect
that is the real reason to call it, sets glibc's `no_dyn_threshold`: the
ratchet stops.
"""
from __future__ import annotations

import ctypes
import logging

logger = logging.getLogger(__name__)

# glibc's mallopt parameter number, from <malloc.h>. Negative, and exposed by
# nothing in the standard library, so it is copied here.
#
# It cannot be checked at runtime, which is worth knowing before trusting the
# return value below: glibc's `mallopt` has no default branch and answers 1
# for a parameter number it has never heard of. A typo here is silent, and its
# only symptom is the 660 MiB this module exists to give back coming back.
M_MMAP_THRESHOLD = -3

# Above every page image these sources actually serve, below the tail that
# does the damage. Measured in the runtime image, 48 threads, bodies drawn
# from the sizes the proxy really sees:
#
#     threshold          300 KiB body    2 MiB body    retained
#     adapted (before)        30.9 us       291.0 us      42 MiB
#     128 KiB                582.7 us      4342.7 us       4 MiB
#     2 MiB                   37.2 us       342.1 us       5 MiB
#
# glibc's own 128 KiB default is the obvious value to freeze at and the wrong
# one. It sends every page image through the kernel -- 19x on the common path,
# and the cost is page zeroing on the way back, which is not a cost that tunes
# away -- to reclaim one more MiB than 2 MiB already reclaims.
#
# What breaks either way it moves. Raise it past `MAX_IMAGE_BYTES` and there
# is no ratchet left to stop, because every body is under it and back on the
# arena. Lower it toward 128 KiB and the typical body, which is 200-500 KiB,
# starts paying for a fault it does not need.
#
# What it bounds: a worker can retain about this much, so the whole pool's
# contribution is `BLOCKING_THREAD_POOL_SIZE` times this -- about 96 MiB,
# against the 660 MiB measured before it was set.
MMAP_THRESHOLD_BYTES = 2 * 1024 * 1024


def configure_allocator() -> bool:
    """Freeze glibc's mmap threshold. True if the call landed.

    Called once, first thing in `lifespan`, and logged either way. The boot
    line is the only way to tell which of the two allocators a running
    container got, and `services/canaries.py` prices its thread allowance
    against one of them -- so anybody measuring this process has to read that
    line before believing a number taken off it.
    """
    try:
        mallopt = ctypes.CDLL(None).mallopt
    except (AttributeError, OSError):
        # A libc that is not glibc, or not a platform where the main program's
        # symbols can be opened at all. There is no ratchet to stop, so this
        # is not fatal -- but it does mean the memory canary's constants were
        # measured against an allocator this process is not running.
        logger.warning(
            "Allocator: no mallopt in this image, so glibc's mmap threshold "
            "is not frozen and this process will hold more than the memory "
            "canary was measured against"
        )
        return False

    mallopt.argtypes = (ctypes.c_int, ctypes.c_int)
    mallopt.restype = ctypes.c_int
    if mallopt(M_MMAP_THRESHOLD, MMAP_THRESHOLD_BYTES) != 1:
        logger.warning(
            "Allocator: mallopt refused an mmap threshold of %s KiB",
            MMAP_THRESHOLD_BYTES // 1024,
        )
        return False

    logger.info(
        "Allocator: glibc mmap threshold frozen at %s KiB, so a freed page "
        "image goes back to the kernel instead of onto a worker's arena",
        MMAP_THRESHOLD_BYTES // 1024,
    )
    return True
