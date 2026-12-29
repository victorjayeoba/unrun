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
| `%unrun 30s` | go back to the newest snapshot that is at least 30 seconds old |
| `%tree` | see the snapshots you can go back to |

The kernel sees the disk of its machine, not the folder your notebook is in. Download data in a cell, and undo covers those files too.

Jupyter itself can run on Linux or macOS, not on Windows.

## Measurements

`spikes/` measures what virtax points can and cannot do for a live Python kernel. The results are in [docs/spike-results.md](docs/spike-results.md).
