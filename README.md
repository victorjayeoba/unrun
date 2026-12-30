<div align="center">

# unrun

### Undo for Jupyter notebooks, even in the middle of a running cell.

The kernel runs in a [virtax](https://github.com/boxd-sh/virtax) machine, and every cell leaves a snapshot of its memory and its disk.<br/>
`%unrun` takes back the last cell. `%unrun 30s` goes back into a training loop, to before the loss turned into `nan`.

**[Try it in your browser](https://victorjayeoba.github.io/unrun/)**: break a training loop, choose how far to go back, and see what a real virtax machine answered. It is a recording, so there is nothing to install.

[![live tests](https://github.com/victorjayeoba/unrun/actions/workflows/live.yml/badge.svg?branch=main)](https://github.com/victorjayeoba/unrun/actions/workflows/live.yml)
[![virtax](https://img.shields.io/badge/virtax-0.1.26-2D2D2D?style=flat-square)](https://github.com/boxd-sh/virtax)

<img src="docs/images/rewind.png" width="820" alt="A notebook whose loss turns into nan at step 1500. The next cell is %unrun 10s, and after it step is 993 and the loss 0.37." />

<sub>The loss is <code>nan</code> from step 1500 on. <code>%unrun 10s</code> brings back the kernel as it was 13 seconds earlier, inside the loop, at step 993. The <a href="tests/live/test_lab.py">live test</a> took this picture.</sub>

</div>

## For the judges

| You look at | In short | Where to check |
| --- | --- | --- |
| What it does with virtax | A cell ends in a point. Undo, rewind and changing branches start a machine from an earlier point, and an idle notebook is a hibernated machine. | [What it uses of virtax](#what-it-uses-of-virtax), [unrun/vm.py](unrun/vm.py) |
| How hard the problem is | The kernel is replaced by an earlier one of itself in the middle of a cell, and Jupyter keeps its connection. | [What was hard](#what-was-hard), [unrun/proxy.py](unrun/proxy.py) |
| How well it is built | Every push runs nine suites on a real virtax, one of which installs everything with the commands on this page. [1,000 of 1,000 rewinds](#1000-rewinds-into-a-cell) into a cell came back right. Limits and bad numbers are written down. | [The runs](https://github.com/victorjayeoba/unrun/actions/workflows/live.yml), [Tests](#tests), [Known limits](#known-limits) |
| What is new | All of it. The first commit is from 28 December 2026, and there is no earlier code. | [The commits](https://github.com/victorjayeoba/unrun/commits/main) |

Made for the virtax holiday hackathon by Victor Jayeoba. A kernel has 2 CPUs, 2 GiB of memory and no GPU for now, and [restarting it deletes its files](#known-limits).

## How it works

```mermaid
flowchart LR
    jupyter["Jupyter"] <-->|"five channels,<br/>never reconnected"| proxy["unrun proxy"]
    proxy <-->|"tunnels"| now["machine with<br/>the kernel"]
    now -.->|"after each cell and<br/>every 10 s inside"| points[("points")]
    points -.->|"undo, rewind,<br/>switch"| next["new machine,<br/>same kernel,<br/>earlier"]
    next ~~~ room[" "]
    style room fill:none,stroke:none
```

Jupyter thinks the proxy is the kernel. The proxy passes messages on, answers the `%` commands itself, asks virtax for points and machines, and swaps the machine behind it. The kernel is a stock ipykernel, and JupyterLab needs no extension.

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
    P->>K: five new tunnels, and are you there?
    K-->>P: the earlier kernel answers
    P-->>J: back to before cell 3
    P->>V: remove the old machine and the later points
```

### What it uses of virtax

| virtax | In unrun |
| --- | --- |
| Points | One after each cell and one every 10 seconds inside a cell. They hold memory, processors and disk, so nothing has to be picklable. |
| Machines from a point | Undo, rewind, `%switch`, and every new kernel, which starts from a point with Python and its packages in place |
| Copy-on-write memory | All kernels start from one point and share its memory until they write to it. In [an experiment](docs/spike-results.md#s2-what-a-branch-costs-in-memory), five more machines on one array of 2 GiB cost 624 MiB together. Python objects [share far less](#measurements). |
| Hibernate and wake | A notebook that is idle for ten minutes gives its memory back, and the next cell wakes it |
| Tunnels | Jupyter's five channels. The kernel listens only inside its own machine |
| Labels | Everything made for a kernel inherits its label, so all of it can be found and removed when something stopped halfway |
| Pool and totals | How much room is left, to give up older snapshots before the pool is full |

## What was hard

The experiments are in [docs/spike-results.md](docs/spike-results.md). Some came before the code, and some found out what was wrong with it.

- **When is a snapshot taken?** `machine.capture` returns in 3 to 6 ms, before the worker has done anything. A cell started then was inside the snapshot meant to come before it, [5 times out of 5](docs/spike-results.md#s4-when-the-snapshot-is-really-taken). The `point-captured` event is too early as well, also 5 of 5. The point's frozen disk turns ready just as the machine goes on, so unrun waits for that: 0 of 20. We observed this order, and virtax does not promise it.
- **Going back into a running cell.** The restored kernel wakes up in the middle of the loop, about to answer connections that no longer exist. The first thing it gets is an interrupt, before any question, so that [little of the loop runs again](docs/spike-results.md#how-long-a-rewind-into-a-cell-takes). The proxy closes the old cell in Jupyter itself. ipykernel [can lose an interrupt](docs/spike-results.md#how-long-a-rewind-into-a-cell-takes) that comes in the middle of a `print`, so the proxy listens and repeats it.
- **Removing a point may free nothing.** Its layer stays in the machine's memory until virtax merges layers, by default [once there are more than eight](docs/spike-results.md#why-the-room-comes-back-late). So when unrun gives up points, it takes a few that live only for a moment, to reach that number.
- **A full pool looks like a dead kernel.** virtax holds a machine still while its snapshot waits for room, and a kernel that is silent for 15 seconds counts as dead. unrun looks how full the pool is before it asks for a snapshot, and takes a new one before it gives up an old one.
- **A small cell that cost 155 MiB.** IPython writes its history to disk, so [every point got a disk layer of its own](docs/spike-results.md#s19-what-fills-the-pool), and virtax keeps those for as long as the machine is there. After 150 small cells the pool was full. The history is in memory now.
- **The undo that changed random numbers.** Asking ipykernel whether it is there makes IPython pick a tip of the day with the user's own `random`. A seeded simulation [gave other results](docs/spike-results.md#s22-random-numbers) after an undo. The comparison with Kishu found this one.

## Run it

### On a fresh server

An x86-64 server with Ubuntu 26.04, KVM and 62 GiB of free disk, and a user other than root who has `sudo` without a password. virtax recommends 4 GiB of memory or more, each kernel can use 2, and our tests had 16.

**Take a server you can spare.** [The script](ci/install-virtax.sh) installs virtax with its kernel module, which then serves ports 80, 443, 7400 and 30000 to 32767 of the server. virtax's installer works over SSH, so the script starts `sshd` and adds a host to your `~/.ssh/config` and a key without a passphrase to your `authorized_keys`. Where Docker runs, it adds two firewall rules that let the machines out. We know of no command that takes virtax off again.

```bash
sudo apt-get update
sudo apt-get install -y curl git python3-venv
git clone https://github.com/victorjayeoba/unrun
cd unrun
ci/install-virtax.sh
source .virtax/env
python3 -m venv .venv
source .venv/bin/activate
pip install . jupyterlab
jupyter lab --no-browser
```

Installing virtax took two minutes on a GitHub runner. Open the address that JupyterLab prints. If the server is somewhere else, forward the port first with `ssh -L 8888:localhost:8888 you@server`. The machines need the internet for the first start, and a firewall that drops forwarded packets, as `ufw` does, keeps them from it.

### With a cluster you have

```bash
python3 -m venv unrun-env
source unrun-env/bin/activate
pip install jupyterlab git+https://github.com/victorjayeoba/unrun
export VIRTAX_API=...      # a control node's address, or https:// and the name of the API
export VIRTAX_API_KEY=...
jupyter lab
```

This needs Python 3.11 or newer, virtax 0.1.26, and a cluster whose machines can reach Docker Hub and PyPI. Jupyter can run on Linux or macOS, not on Windows. No test covers this way: all of ours had Jupyter on the same server as virtax.

### In the notebook

Pick **Python 3 (unrun)** in the launcher. The first start on a cluster builds the machine every kernel starts from, which took about half a minute on a GitHub runner. The kernel is Python 3.12 with numpy and pandas, and `%pip install` adds the rest.

| Type | To |
| --- | --- |
| `%unrun` | go back to before the last cell, or take back the one that is running |
| `%unrun 3` | go back to before cell `[3]`, if that is one of the last 20 |
| `%unrun 30s` | go back 30 seconds or a little more, also into the middle of a cell |
| `%branch fast` | try something else from here, on a branch of that name |
| `%switch main` | go to another branch, as you left it |
| `%tree` | see the branches and the snapshots you can go back to |

Each goes in a cell of its own. [docs/guide.md](docs/guide.md) says how they behave.

<div align="center">
<img src="docs/images/branch.png" width="820" alt="A notebook that trains once, branches to try a high learning rate, switches back to main and tries a lower one there." />

<sub>Two learning rates from the same trained state. Each branch only knows its own runs.</sub>
</div>

## What comes back

[Kishu](https://github.com/illinoisdata/kishu) is the closest thing to unrun that we know of. It saves the variables of a notebook after each cell, runs in any Jupyter and needs no server. unrun saves the whole machine. The same ten cases went through both. In each, one cell makes something, the next one spoils it, and after an undo we ask for it again. We chose the cases, and [bench/correct.py](bench/correct.py) has them. One that we left out goes to Kishu: its saved variables are still there after the kernel is restarted, and with unrun nothing is.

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

Every answer is in [this run](https://github.com/victorjayeoba/unrun/actions/runs/52530055412).
<!-- /comparison -->

### 1,000 rewinds into a cell

About 100 times a second, a cell adds to a list, writes to a random place in 32 MiB of memory, and adds to a file and to a database in memory. Then it keeps running, spoils its data and fails, or kills the kernel, and we rewind into the middle of it. The same work done again outside the machine says what each part should be. Only the very last step may be half done, as with the stop button. Any other difference, a point newer than asked for, or no answer at all makes the rewind a wrong one. [bench/rewinds.py](bench/rewinds.py)

<!-- rewinds -->
**1,000 of 1,000 were right**, on 20 servers with 25 in each notebook, in [this run](https://github.com/victorjayeoba/unrun/actions/runs/52608476533).

| The cell | Rewinds | Right | Half took less than | Slowest |
| --- | --- | --- | --- | --- |
| still ran | 715 | 715 | 0.68 s | 3.00 s |
| killed the kernel | 144 | 144 | 0.73 s | 31.6 s |
| spoiled its data and failed | 141 | 141 | 0.79 s | 2.50 s |

We rewound 3 more notebooks 60 times each. In all of them the first 30 were right.
<!-- /rewinds -->

- **It took three rounds.** A try with 30 found the first bug. The rounds of 1,000 after it got [948](https://github.com/victorjayeoba/unrun/actions/runs/52588292309), because unrun stopped taking snapshots inside cells after about 17 rewinds of a notebook, and [996](https://github.com/victorjayeoba/unrun/actions/runs/52599969541). None brought back wrong data: unrun went to before the cell instead of into it, and once to a moment 0.15 seconds newer than asked for. We fixed what they found and counted all 1,000 again.
- **A notebook like this one has room for 30 to 35 rewinds.** Then virtax's pool is too full for snapshots inside cells, and `%unrun` goes back to before the cell and says so. A restart of the kernel gives the room back. So we counted 25 in each notebook, and the three red jobs of the run are the ones with 60.
- **Eight of the killed kernels took 31 seconds to come back.** Their newest snapshot was from just before the end and died again, which unrun notices after 30 seconds. Then it takes the one before.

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

virtax 0.1.26 on one server with 4 CPUs and 16 GiB, which is itself inside a virtual machine, in [this run](https://github.com/victorjayeoba/unrun/actions/runs/52530055412): cells on AMD EPYC 9V74 80-Core Processor, inside on AMD EPYC 7763 64-Core Processor, undo on INTEL(R) XEON(R) PLATINUM 8573C, branch on AMD EPYC 9V45 96-Core Processor, sleep on INTEL(R) XEON(R) PLATINUM 8573C, forks on AMD EPYC 7763 64-Core Processor.
<!-- /numbers -->

The four times for making new data were 6.4, 9.0, 12.1 and 19.0 seconds, in that order: it gets slower as more is kept. The last two rows start machines side by side to measure what they share, which unrun does not do with branches.

[bench/run.py](bench/run.py) measured these, [bench/results](bench/results) has every sample, and a test fails when this table says anything else. GitHub's servers are not alike, so compare rows only where the CPU is the same: `%branch` took 0.16 seconds in [one run](https://github.com/victorjayeoba/unrun/actions/runs/52526347394) and 0.39 in [another](https://github.com/victorjayeoba/unrun/actions/runs/52521043940).

[A later run](https://github.com/victorjayeoba/unrun/actions/runs/52548093460) of the finished code got slower servers for the cells: a small cell took 0.34 s, against 0.008 without unrun, and rewriting 500 MiB took 10.1 s. `%unrun` took 0.37 s. One `%branch` of the twenty took 10.6 s, for the reason under [Speed and room](#known-limits).

## Known limits

**What you can lose**

- **Restarting the kernel or stopping Jupyter deletes the machine and its disk.** Saved models, downloads and installed packages go with it. Copy out what you want to keep.
- There is no redo. Make a `%branch` first if you may want the present back.
- Undo reaches back 20 cells on each branch.
- A kernel that dies in the very seconds in which its older snapshots are given up cannot be brought back.

**Speed and room**

- Every small cell takes about a quarter to a third of a second longer, which adds up in "Run all", and the training loop we measured ran 13% slower.
- A cell that changes or makes much data is slower still, 6.4 seconds against 0.02 for rewriting 500 MiB. The first write to each piece of memory after a snapshot costs extra. On nested servers like ours virtax 0.1.26 made it 2.6 to 5 times slower than 0.1.25 where nothing had read the memory since ([our report](https://github.com/boxd-sh/virtax/issues/3051)).
- A cell that writes files keeps about 100 MiB of virtax's pool until the kernel restarts, because virtax does not merge the layers of a disk yet ([our report](https://github.com/boxd-sh/virtax/issues/3053)). Sleep and going back give a part of it back.
- A new branch keeps [about 500 MiB of the pool](docs/spike-results.md#s17-branches-made-quickly), so some forty of them fill one of 32 GiB. After that cells go on without new snapshots, the ones you have stay, and unrun says so. It looks at the room before each snapshot, because one taken while the kernel's disk waits for room holds the kernel still ([our report](https://github.com/boxd-sh/virtax/issues/3052)).
- unrun cannot tell its snapshots from other data. When more than half of the server's room is in use as a cell begins, by anyone, there are no snapshots inside it until there is room again, and a kernel whose own share has grown gives up its older ones. It says both. Giving them up waits up to 10 seconds for the room to come back, and in vain when it is other branches that hold it.

virtax's developers confirmed all three reports. The fix for the kernel that stands still is due in their next release.

**Going back**

- Only the machine goes back. An email that a cell sent stays sent, a row in a database elsewhere stays there, and connections to the outside are dead after an undo.
- A rewound loop runs on for 0.1 to 0.2 seconds before it stops, and for one to five when the first interrupt gets lost. One step can be half done, as with the stop button.
- There is no snapshot while one long call into C code holds Python.
- The machine's clock does not go back, so code that measures time sees a jump.

**In general**

- A kernel has 2 CPUs and 2 GiB of memory, which is fixed for now, and no GPU.
- The kernel sees the disk of its machine, not the folder your notebook is in. Load data in a cell, and undo covers those files too.
- One branch runs at a time, and branches cannot be deleted.
- All kernels of a cluster share one virtax network. A server that a cell starts can be reached from other notebooks' machines.
- When the server loses power, what unrun made stays in virtax. All of it has the label `unrun-kernel`, but nothing removes it on its own.
- It has run on clusters of one server only. While virtax's control node is away, cells wait. After about 15 seconds the kernel counts as dead, and `%unrun` brings it back once virtax is there again.

## Tests

- **On real virtax:** 41 tests in eight suites, each suite on a fresh GitHub runner, for every push. They train a model and rewind it, kill kernels, restart virtax's control plane, fill the pool, click through JupyterLab, and check after each test that no machine, point or disk is left. [tests/live](tests/live)
- **This page:** [one more suite](tests/live/test_readme.py) runs the commands under "On a fresh server" as they are written here, on a GitHub runner without virtax and without package lists, and then undoes a cell in JupyterLab.
- **Without virtax:** 257 tests with a stand-in for virtax, most of them with real ipykernels. [One](tests/unit/test_random.py) plays random games of cells, undos, branches, crashes and failures of virtax, and compares what the user sees with a simple model. [tests/unit](tests/unit)
- **The page to try:** [a test in Chrome](tests/page/test_page.py) presses every button, at the size of a desktop and of a phone, and compares what the page shows with [the recording](docs/recording.json).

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
docs/index.html        the page to try in the browser
```

## Licence

[MIT](LICENSE)
