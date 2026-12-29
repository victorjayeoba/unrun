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


HOLD = """
import numpy as np
data = np.random.default_rng(0).integers(0, 200, size=700 * 2**20, dtype=np.uint8)
first = int(data[0])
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


def test_points_after_cells_stay_within_their_share(client, machines):
    """Each cell rewrites 700 MiB, so twenty points would hold 14 GiB of the 16."""
    run(client, HOLD)
    held, said = [], []
    for n in range(1, 21):
        said.append(run(client, "data += 1", timeout=60))
        held.append(machines.pool_used())
    print("pool, as a share of memory:", " ".join(f"{share:.2f}" for share in held))
    told = [n for n, text in enumerate(said, 1) if "any more" in text]
    print("gave up the earlier points before cells", [n + 1 for n in told])
    assert 1 <= len(told) <= 6
    assert max(held) < 0.85
    assert run(client, "%unrun", timeout=60) == "back to before cell 21"
    assert run(client, "int(data[0]) - first", timeout=60).endswith("19")
