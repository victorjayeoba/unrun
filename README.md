<div align="center">

# unrun

### Undo for Jupyter notebooks, even in the middle of a running cell.

The kernel runs in a [virtax](https://github.com/boxd-sh/virtax) machine, and every cell leaves a snapshot of its memory and its disk.<br/>
`%unrun` takes back the last cell. `%unrun 30s` goes back into a training loop, to before the loss turned into `nan`.

[![live tests](https://github.com/victorjayeoba/unrun/actions/workflows/live.yml/badge.svg?branch=main)](https://github.com/victorjayeoba/unrun/actions/workflows/live.yml)
[![virtax](https://img.shields.io/badge/virtax-0.1.26-2D2D2D?style=flat-square)](https://github.com/boxd-sh/virtax)

<img src="docs/images/rewind.png" width="820" alt="A notebook whose loss turns into nan at step 1500. The next cell is %unrun 10s, and after it step is 984 and the loss 0.374." />

<sub>The loss is <code>nan</code> from step 1500 on. <code>%unrun 10s</code> brings back the kernel as it was at step 984, inside the loop. The <a href="tests/live/test_lab.py">live test</a> took this picture.</sub>

</div>

## For the judges

| You look at | In short | Where to check |
| --- | --- | --- |
| What it does with virtax | A cell ends in a point. Undo, rewind and branches start machines from points, and an idle notebook is a hibernated machine. | [What it uses of virtax](#what-it-uses-of-virtax), [unrun/vm.py](unrun/vm.py) |
| How hard the problem is | The kernel is replaced by an earlier one of itself in the middle of a cell, and Jupyter keeps its connection. | [What was hard](#what-was-hard), [unrun/proxy.py](unrun/proxy.py) |
| How well it is built | Every push runs nine suites on a real virtax, one of which follows this page on an empty server. Limits and bad numbers are written down. | [The runs](https://github.com/victorjayeoba/unrun/actions/workflows/live.yml), [Tests](#tests), [Known limits](#known-limits) |
| What is new | All of it. The first commit is from 28 December 2026, and there is no earlier code. | [The commits](https://github.com/victorjayeoba/unrun/commits/main) |

Made for the virtax holiday hackathon by Victor Jayeoba.

## Run it

### On a fresh server

An x86-64 server with Ubuntu 26.04, KVM, 62 GiB of free disk and `sudo` without a password. Take one you can spare: the script installs virtax with its kernel module, and adds an SSH key of its own to your `authorized_keys`, because virtax's installer works over SSH. That took two minutes on a GitHub runner.

```bash
sudo apt-get install -y git python3-venv
git clone https://github.com/victorjayeoba/unrun
cd unrun
ci/install-virtax.sh
source .virtax/env
python3 -m venv .venv
source .venv/bin/activate
pip install . jupyterlab
jupyter lab --no-browser
```

Open the address it prints. If the server is somewhere else, forward the port first with `ssh -L 8888:localhost:8888 you@server`.

### With a cluster you have

```bash
pip install jupyterlab git+https://github.com/victorjayeoba/unrun
export VIRTAX_API=...      # the address of the cluster's API
export VIRTAX_API_KEY=...
jupyter lab
```

Jupyter can run on Linux or macOS, not on Windows. All our tests had it on the same server as virtax.

### In the notebook

Pick **Python 3 (unrun)** in the launcher. The first start on a cluster builds the machine every kernel starts from, which took about half a minute on a GitHub runner.

| Type | To |
| --- | --- |
| `%unrun` | go back to before the last cell, or take back the one that is running |
| `%unrun 3` | go back to before cell 3 |
| `%unrun 30s` | go back 30 seconds, also into the middle of a cell |
| `%branch fast` | try something else from here, on a branch of that name |
| `%switch main` | go to another branch, as you left it |
| `%tree` | see the branches and the snapshots you can go back to |

[docs/guide.md](docs/guide.md) says how each of them behaves.

<div align="center">
<img src="docs/images/branch.png" width="820" alt="A notebook that trains once, branches to try a high learning rate, switches back to main and tries a lower one there." />

<sub>Two learning rates from the same trained state. Each branch only knows its own runs.</sub>
</div>

## How it works

```mermaid
flowchart LR
    lab["JupyterLab"] <--> server["Jupyter server"]
    server <-->|"five channels,<br/>never reconnected"| proxy["unrun proxy"]
    proxy <-->|"virtax tunnels"| now["machine<br/>with the kernel"]
    proxy -->|"capture, create,<br/>hibernate, remove"| api["virtax API"]
    api -.->|"after each cell and<br/>every 10 s inside one"| points[("points")]
    points -.->|"undo, rewind, switch"| next["new machine,<br/>same kernel, earlier"]
```

Jupyter thinks the proxy is the kernel. The proxy passes messages on, answers the `%` commands itself, and swaps the machine behind it. The kernel is a stock ipykernel, and JupyterLab needs no extension.

This is one cell and its undo:

```mermaid
sequenceDiagram
    participant J as Jupyter
    participant P as unrun proxy
    participant V as virtax
    participant K as kernel
    J->>P: run cell 3
    P->>K: cell 3
    K-->>J: output, done
    P->>V: capture the machine
    V-->>P: agreed
    P->>V: is the point's disk ready?
    V-->>P: yes, so the snapshot is taken
    Note over P,K: only now may cell 4 run
    J->>P: %unrun
    P->>V: create a machine from the point before cell 3
    V-->>P: it runs, with the memory of that moment
    P->>K: five new tunnels, and a question on each side
    K-->>P: the earlier kernel answers
    P-->>J: back to before cell 3
    P->>V: remove the old machine and the later points
```

### What it uses of virtax

| virtax | In unrun |
| --- | --- |
| Points | One after each cell and one every 10 seconds inside a cell. They hold memory, processors and disk, so nothing has to be picklable. |
| Machines from a point | Undo, rewind, `%switch`, and every new kernel, which starts from a point with Python and its packages in place |
| Copy-on-write memory | [Five more kernels](docs/spike-results.md#s2-what-a-branch-costs-in-memory) on the same array of 2 GiB cost 255 MiB together. Python objects [share far less](#measurements). |
| Hibernate and wake | A notebook that is idle for ten minutes gives its memory back, and the next cell wakes it |
| Tunnels | Jupyter's five channels, with no port open to the outside |
| Labels | Everything made for a kernel inherits its label, so all of it can be found and removed, whatever stopped halfway |
| Pool and totals | How much room snapshots take, to give some up before the pool is full |

## What was hard

Each of these was measured first, and the experiments are in [docs/spike-results.md](docs/spike-results.md).

- **When is a snapshot taken?** `machine.capture` returns in 3 to 6 ms, before the worker has done anything. A cell started then was inside the snapshot meant to come before it, [5 times out of 5](docs/spike-results.md#s4-when-the-snapshot-is-really-taken). The point's frozen disk turns ready just as the machine goes on, so unrun waits for that: 0 of 20.
- **Going back into a running cell.** The restored kernel wakes up in the middle of the loop, about to answer connections that no longer exist. The first thing it gets is an interrupt, before any question, so that [little of the loop runs again](docs/spike-results.md#how-long-a-rewind-into-a-cell-takes). The proxy closes the old cell in Jupyter itself. ipykernel can lose an interrupt that comes in the middle of a `print`, 19 of 62 times on a GitHub runner, so the proxy listens and repeats it.
- **Removing a point frees nothing.** Its layer stays in the machine's memory until virtax merges layers, which it does [once there are more than eight](docs/spike-results.md#why-the-room-comes-back-late). After giving up points unrun takes as many short-lived ones as are missing for a merge, waits for it, and then takes the present again.
- **A full pool looks like a dead kernel.** virtax holds a machine still while its snapshot waits for room, and a kernel that is silent for 15 seconds counts as dead. unrun asks for no snapshot that may not fit, and never gives up an old point before a new one is known to fit.
- **A small cell that cost 155 MiB.** IPython writes its history to disk, so [every point got a disk layer of its own](docs/spike-results.md#s19-what-fills-the-pool), and virtax keeps those for as long as the machine is there. After 150 small cells the pool was full. The history is in memory now.
- **The undo that changed random numbers.** Asking ipykernel whether it is there makes IPython pick a tip of the day with the user's own `random`. A seeded simulation [gave other results](docs/spike-results.md#s22-random-numbers) after an undo. The comparison with Kishu found this one.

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

Every answer: unrun in [this run](https://github.com/victorjayeoba/unrun/actions/runs/52530055412), Kishu in [this run](https://github.com/victorjayeoba/unrun/actions/runs/52530055412).
<!-- /comparison -->

## Measurements

These are from GitHub's free runners, which are virtual machines themselves. virtax is made for real servers, and we have not measured it on one.

<!-- numbers -->
| | Median | Worst | Times |
| --- | --- | --- | --- |
| A small cell, in the same machine without unrun | 0.004 s | 0.005 s | 30 |
| A small cell | 0.24 s | 0.47 s | 30 |
| A small cell behind one that made 500 MiB of data | 0.55 s | 2.32 s | 6 |
| Rewriting 500 MiB, without unrun | 0.022 s | 0.024 s | 6 |
| Rewriting 500 MiB | 6.37 s | 6.45 s | 6 |
| Making 500 MiB of new data, without unrun | 4.47 s | 5.64 s | 4 |
| Making 500 MiB of new data | 10.6 s | 19.0 s | 4 |
| A training loop, without unrun | 228 steps/s | 220 steps/s | 3 |
| A training loop | 198 steps/s | 198 steps/s | 3 |
| `%unrun` | 0.42 s | 0.49 s | 10 |
| `%unrun` with 1 GiB of data | 0.46 s | 0.48 s | 10 |
| `%unrun` of a cell that still runs | 0.34 s | 0.37 s | 5 |
| `%unrun 1s` into a cell that still runs | 2.20 s | 4.53 s | 5 |
| `%branch` | 0.31 s | 0.68 s | 20 |
| `%switch` | 0.54 s | 1.08 s | 20 |
| The first cell after the machine slept, with 1 GiB of data | 0.87 s | 1.07 s | 4 |
| Memory that sleep gave back | 1834 MiB | 1729 MiB | 4 |
| Memory of 8 more kernels that read one array of 512 MiB | 351 MiB | 351 MiB | 1 |
| Memory of 8 more kernels that read 512 MiB of Python objects | 4335 MiB | 4335 MiB | 1 |

virtax 0.1.26 on one server with 4 CPUs and 16 GiB, which is itself inside a virtual machine: cells on [AMD EPYC 9V74 80-Core Processor](https://github.com/victorjayeoba/unrun/actions/runs/52530055412), inside on [AMD EPYC 7763 64-Core Processor](https://github.com/victorjayeoba/unrun/actions/runs/52530055412), undo on [INTEL(R) XEON(R) PLATINUM 8573C](https://github.com/victorjayeoba/unrun/actions/runs/52530055412), branch on [AMD EPYC 9V45 96-Core Processor](https://github.com/victorjayeoba/unrun/actions/runs/52530055412), sleep on [INTEL(R) XEON(R) PLATINUM 8573C](https://github.com/victorjayeoba/unrun/actions/runs/52530055412), forks on [AMD EPYC 7763 64-Core Processor](https://github.com/victorjayeoba/unrun/actions/runs/52530055412).
<!-- /numbers -->

[bench/run.py](bench/run.py) measured these, [bench/results](bench/results) has every sample, and a test fails when this table says anything else. GitHub's servers are not alike, so compare rows only where the CPU is the same: `%branch` took 0.16 seconds in [one run](https://github.com/victorjayeoba/unrun/actions/runs/52526347394) and 0.39 in [another](https://github.com/victorjayeoba/unrun/actions/runs/52521043940).

## Known limits

**Speed and room**

- A cell that changes or makes much data is slower than without unrun, 6.4 seconds against 0.02 for rewriting 500 MiB. The first write to each piece of memory after a snapshot costs extra, and a nested machine probably makes that worse.
- A cell that writes files keeps about 100 MiB of virtax's pool until the kernel restarts. Sleep and going back give a part of it back.
- About 37 branches made one after the other fill a pool of 32 GiB. After that cells go on without new snapshots, the ones you have stay, and unrun says so.
- When snapshots hold half of the server's room, the older ones of your branch go, and unrun says that too.
- A kernel has 2 CPUs and 2 GiB of memory. That is fixed for now.

**Going back**

- Only the machine goes back. An email that a cell sent stays sent, a row in a database elsewhere stays there, and connections to the outside are dead after an undo.
- There is no redo. Make a `%branch` first if you may want the present back.
- A rewound loop runs on for 0.1 to 0.2 seconds before it stops, and one step can be half done, as with the stop button.
- There is no snapshot while one long call into C code holds Python.
- The machine's clock does not go back, so code that measures time sees a jump.
- A kernel that dies in the very seconds in which its older snapshots are given up cannot be brought back.

**In general**

- The kernel sees the disk of its machine, not the folder your notebook is in. Download data in a cell, and undo covers those files too.
- One branch runs at a time. Branches cannot be deleted, and restarting the kernel forgets them.
- It has run on clusters of one server only. While virtax's control node is away, cells wait. After about 15 seconds the kernel counts as dead, and `%unrun` brings it back once virtax is there again.

## Tests

- **On real virtax:** 40 tests in eight suites, each suite on a fresh GitHub runner, for every push. They train a model and rewind it, kill kernels, restart virtax's control plane, fill the pool, click through JupyterLab, and check after each test that no machine, point or disk is left. [tests/live](tests/live)
- **This page:** [one more suite](tests/live/test_readme.py) runs the commands under "On a fresh server" as they are written here, on a runner without virtax, and then undoes a cell in JupyterLab.
- **Without virtax:** 224 tests with real ipykernels and a stand-in for virtax. [One](tests/unit/test_random.py) plays random games of cells, undos, branches, crashes and failures of virtax, and compares what the user sees with a simple model. [tests/unit](tests/unit)

```bash
uv sync
uv run pytest -n 3
```

## Find your way

```
unrun/proxy.py         stands between Jupyter and the kernel, and does the work
unrun/vm.py            all calls to virtax
unrun/tree.py          the points and branches, and which ones to keep
unrun/magics.py        the % commands
unrun/wire.py          Jupyter's messages, signed
unrun/provisioner.py   how Jupyter starts and stops all of this
spikes/                the experiments behind the decisions
bench/                 the measurements above
```
