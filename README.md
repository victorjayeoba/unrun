# unrun

Undo for Jupyter notebooks. The kernel runs in a [virtax](https://github.com/boxd-sh/virtax) machine, every finished cell is a snapshot with memory, and `%unrun` goes back to before it ran.

Work in progress for the virtax holiday hackathon, started on 28 December 2026.

## Try it

You need a virtax cluster. One server is enough, and [ci/install-virtax.sh](ci/install-virtax.sh) is how our tests set one up on a fresh GitHub runner.

```bash
pip install jupyterlab git+https://github.com/victorjayeoba/unrun
export VIRTAX_API=...      # the address of the cluster's API
export VIRTAX_API_KEY=...
jupyter lab
```

Pick **Python 3 (unrun)** in the launcher. The first start on a cluster builds the machine every kernel starts from, which took about half a minute on a GitHub runner.

| Type | To |
| --- | --- |
| `%unrun` | go back to before the last cell, or take back the one that is running |
| `%unrun 3` | go back to before cell 3 |
| `%unrun 30s` | go back 30 seconds, also into the middle of a cell |
| `%tree` | see the snapshots you can go back to |

The kernel sees the disk of its machine, not the folder your notebook is in. Download data in a cell, and undo covers those files too.

Jupyter itself can run on Linux or macOS, not on Windows.

## Inside a long cell

Your training loop has run for ten minutes and the loss has just turned into `nan`. `%unrun 30s` gives you the kernel as it was before that, in the middle of the loop, with the weights and the history of that moment. It works while the cell runs, after it has ended, and after it has killed the kernel.

- While a cell runs there is a snapshot every 10 seconds. You land on the newest one that is old enough, and the answer says how far back that was.
- The loop does not go on from there. It is stopped, and you have its variables.
- The snapshots inside a cell stay until you run the next one. Once they take more than a quarter of the server's memory they are dropped, and from then on they come half as often. There are none while all snapshots together hold more than half of it.

What it cannot do:

- The restored loop runs on for a moment before it stops, one or two tenths of a second in our tests. A step can be half done, as with the stop button, and code that quietly saves something when it is stopped has 5 seconds for it.
- The clock of the machine does not go back. Code that measures how long it has been running sees a jump.
- There is no snapshot while one long call into C code holds Python, because such a kernel could not be stopped either.

## Measurements

`spikes/` measures what virtax points can and cannot do for a live Python kernel. The results are in [docs/spike-results.md](docs/spike-results.md).
