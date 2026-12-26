"""Fills some memory gradually while keeping one core busy, like a render or a build."""

import sys
import time

megabytes, seconds = int(sys.argv[1]), float(sys.argv[2])
start, held = time.process_time(), []
while time.process_time() - start < seconds:
    if len(held) < megabytes and len(held) / megabytes < 2 * (time.process_time() - start) / seconds:
        held.append(bytearray(b"x") * (1024 * 1024))
    else:
        sum(range(10_000))
print(f"finished holding {len(held)} MB")
