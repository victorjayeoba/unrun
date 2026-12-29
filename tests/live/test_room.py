import time

from helpers import run, start

REWRITE = """
import time
import numpy as np
block = 20 * 2**20
data = np.zeros(45 * block, dtype=np.uint8)
n, began = 0, time.monotonic()
while True:
    n += 1
    data[n % 45 * block :][:block] = n % 251
    time.sleep(max(0, began + n * 0.1 - time.monotonic()))
"""


def test_points_inside_a_cell_stay_within_their_share(client, machines):
    """The cell writes 200 MB a second, so a point every 10 s holds the whole 900."""
    start(client, REWRITE)
    held = []
    for _ in range(50):
        held.append(machines.pool_used())
        time.sleep(2)
    print("pool, as a share of memory:", " ".join(f"{share:.2f}" for share in held))
    falls = [before - after for before, after in zip(held, held[1:])]
    assert max(falls) > 0.1
    assert max(held) - held[0] < 0.6
    assert "inside cell 1" in run(client, "%unrun 1s")
    # It may come after a word about points that were left out for want of room.
    assert run(client, "data.nbytes // 2**20").endswith("900")
