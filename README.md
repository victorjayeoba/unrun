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
| `%branch fast` | try something else from here, on a branch of that name |
| `%switch main` | go to another branch, as you left it |
| `%tree` | see the branches and the snapshots you can go back to |

The kernel sees the disk of its machine, not the folder your notebook is in. Download data in a cell, and undo covers those files too.

Jupyter itself can run on Linux or macOS, not on Windows.

## Inside a long cell

Your training loop has run for ten minutes and the loss has just turned into `nan`. `%unrun 30s` gives you the kernel as it was before that, in the middle of the loop, with the weights and the history of that moment. It works while the cell runs, after it has ended, and after it has killed the kernel.

- While a cell runs there is a snapshot every 10 seconds. You land on the newest one that is old enough, and the answer says how far back that was.
- The loop does not go on from there. It is stopped, and you have its variables.
- The snapshots inside a cell stay until you run the next one. Once they take more than a quarter of the server's [room for snapshots](#memory) they are dropped, and from then on they come half as often. There are none while all snapshots together hold more than half of it.

What it cannot do:

- The restored loop runs on for a moment before it stops, one or two tenths of a second in our tests. A step can be half done, as with the stop button, and code that quietly saves something when it is stopped has 5 seconds for it.
- The clock of the machine does not go back. Code that measures how long it has been running sees a jump.
- There is no snapshot while one long call into C code holds Python, because such a kernel could not be stopped either.

## Branches

You have loaded the data and trained for a while, and there are two ways to go on. `%branch fast` starts a second line from this moment, `%switch main` brings back the first one as you left it, and undo works on each of them.

```
* main: start, cell 1, cell 2
  fast, from cell 1 of main: cell 2
```

- A branch you are not on has no machine. It is its snapshots, and `%switch` starts a machine from the last one. [How long both take](#measurements) depends on how much is new: right after a cell that made 512 MiB of data they took 3.1 to 4.4 seconds in [this test run](https://github.com/victorjayeoba/unrun/actions/runs/52524578672), because they wait until all of it is stored.
- One branch runs at a time, and a command waits for the cells before it, so "Run all" works.
- Only the kernel changes. The cells and outputs in your notebook stay as they are.
- Restarting the kernel forgets the branches.

## Memory

- The room for snapshots is the server's memory and virtax's pool on its disk, whichever is fuller. virtax keeps a part of the pool free, 8 of 32 GiB on our test servers.
- Each branch keeps its last 20 snapshots. When all snapshots on the server hold more than half of the room, unrun gives up the older ones of the branch you are on and says so under the next cell. You keep your variables, and undo starts again from there. Other branches keep what they hold.
- After ten minutes in which nothing was asked of the kernel, its machine sleeps and its memory is free for others. The next cell wakes it. It stays awake while a widget, a thread or a process in it is computing. One that only waits, for a download say, does not count.
- A cell that writes files, even small ones, keeps about 100 MiB of the pool. Sleep, going back and changing branches give a part of it back, and restarting the kernel all of it.
- When there is no room left, cells go on without new snapshots, the ones you have stay, and unrun says so.
- A cell that changes or makes much data is slower than without unrun, because the first write to each piece of memory after a snapshot costs extra. The table below has the price. We measured it on virtual machines, where it is high, and not yet on a real server.

## What comes back

[Kishu](https://github.com/illinoisdata/kishu) is the closest thing to unrun that we know of. It saves the variables of a notebook after each cell, runs in any Jupyter and needs no server. unrun saves the whole machine. The same ten cells went through both: one cell, a second one that spoils something, undo, and a question. We chose the cases, and [bench/correct.py](bench/correct.py) has them.

<!-- comparison -->
| | unrun | Kishu |
| --- | --- | --- |
| A list | yes | yes |
| A half-used generator | yes | yes |
| The next random number | yes | no |
| An environment variable | yes | no |
| An open file | yes | yes |
| A file on the disk | yes | no |
| A database in memory | yes | yes |
| A thread that still runs | yes | no |
| A cell that still runs | yes | yes |
| A kernel that died | yes | yes |

Every answer: unrun in [this run](https://github.com/victorjayeoba/unrun/actions/runs/52526347394), Kishu in [this run](https://github.com/victorjayeoba/unrun/actions/runs/52526347394).
<!-- /comparison -->

## Measurements

<!-- numbers -->
| | Median | Worst | Times |
| --- | --- | --- | --- |
| A small cell, in the same machine without unrun | 0.01 s | 0.01 s | 30 |
| A small cell | 0.28 s | 0.38 s | 30 |
| A small cell behind one that made 500 MiB of data | 0.65 s | 0.72 s | 6 |
| Rewriting 500 MiB, without unrun | 0.05 s | 0.05 s | 6 |
| Rewriting 500 MiB | 7.91 s | 8.12 s | 6 |
| Making 500 MiB of new data, without unrun | 5.32 s | 6.40 s | 4 |
| Making 500 MiB of new data | 14.7 s | 21.6 s | 4 |
| A training loop, without unrun | 230 steps/s | 224 steps/s | 3 |
| A training loop | 210 steps/s | 202 steps/s | 3 |
| `%unrun` | 0.51 s | 0.57 s | 10 |
| `%unrun` with 1 GiB of data | 0.40 s | 0.45 s | 10 |
| `%unrun` of a cell that still runs | 0.37 s | 0.38 s | 5 |
| `%unrun 1s` into a cell that still runs | 1.72 s | 2.70 s | 5 |
| `%branch` | 0.16 s | 0.17 s | 20 |
| `%switch` | 0.33 s | 0.49 s | 20 |
| The first cell after the machine slept, with 1 GiB of data | 0.78 s | 0.98 s | 4 |
| Memory that sleep gave back | 1752 MiB | 1727 MiB | 4 |
| Memory of 8 more kernels that read one array of 512 MiB | 326 MiB | 326 MiB | 1 |
| Memory of 8 more kernels that read 512 MiB of Python objects | 4321 MiB | 4321 MiB | 1 |

virtax 0.1.26 on one server with 4 CPUs and 16 GiB, which is itself inside a virtual machine: cells on [Intel(R) Xeon(R) Platinum 8370C CPU @ 2.80GHz](https://github.com/victorjayeoba/unrun/actions/runs/52526347394), inside on [INTEL(R) XEON(R) PLATINUM 8573C](https://github.com/victorjayeoba/unrun/actions/runs/52526347394), undo on [AMD EPYC 7763 64-Core Processor](https://github.com/victorjayeoba/unrun/actions/runs/52526347394), branch on [Intel(R) Xeon(R) 6975P-C](https://github.com/victorjayeoba/unrun/actions/runs/52526347394), sleep on [AMD EPYC 9V74 80-Core Processor](https://github.com/victorjayeoba/unrun/actions/runs/52526347394), forks on [AMD EPYC 9V74 80-Core Processor](https://github.com/victorjayeoba/unrun/actions/runs/52526347394).
<!-- /numbers -->

[bench/run.py](bench/run.py) measured these, [bench/results](bench/results) has every sample, and a test fails when this table says anything else. GitHub's servers are not alike, so compare rows only where the CPU is the same: in [another run](https://github.com/victorjayeoba/unrun/actions/runs/52521043940) `%branch` took 0.39 seconds and `%switch` 0.72.

`spikes/` measures what virtax points can and cannot do for a live Python kernel. The results are in [docs/spike-results.md](docs/spike-results.md).
