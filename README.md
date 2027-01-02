<div align="center">

# unrun

### Undo for Jupyter notebooks, down to the line that broke your training.

`%unrun loss > 10` finds the line that did it and puts you back just before it, with every variable as it was.<br/>
`%%try loss > 10` goes on from that moment with several fixes at once, each in a copy of the live kernel, and says which of them last.<br/>
Nothing watched the loop while it ran. Copies of the kernel's [virtax](https://github.com/boxd-sh/virtax) machine run it again, side by side, from snapshots of its memory.<br/>
`%unrun` takes back the last cell, and `%unrun 30s` goes back into the middle of a running one.

**[Watch the film](https://youtu.be/ApOdEFKjALE)** (2:32), or **[try it in your browser](https://victorjayeoba.github.io/unrun/)**: break a training loop, choose how far to go back, let it find the line, try three fixes from there, and see what a real virtax machine answered. It is a recording, so there is nothing to install.

[![live tests](https://github.com/victorjayeoba/unrun/actions/workflows/live.yml/badge.svg?branch=main)](https://github.com/victorjayeoba/unrun/actions/workflows/live.yml)
[![virtax](https://img.shields.io/badge/virtax-0.1.30-2D2D2D?style=flat-square)](https://github.com/boxd-sh/virtax)

<img src="docs/images/search.png" width="820" alt="A notebook whose loss turns into nan at step 1500. The next cell is %unrun loss > 10. It answers with line 21, where the loss went from 6.592 to 15.07, and after it step is 1208." />

<sub>The loss is <code>nan</code> from step 1500 on, and the training still runs. <code>%unrun loss > 10</code> names line 21, 49 seconds earlier, and the kernel stands just before it, at step 1208. From <a href="https://github.com/victorjayeoba/unrun/actions/runs/52747572488">a recording on a real virtax</a>.</sub>

</div>

## For the judges

| You look at | In short | Where to check |
| --- | --- | --- |
| What it does with virtax | `%%try` holds a copy of the live notebook just before the line that broke the training, in the middle of a running cell, and takes a point of it there. Each fix is a machine started from that one point, so they differ by nothing but the fix, and the one that lasts can become your notebook. Up to three copies find the line first, by running the training again side by side, cut off from the internet. Undo, rewind and branches are machines from earlier points too, and an idle notebook is a hibernated one. Two faults in virtax that we found on the way are fixed in [0.1.27](https://github.com/boxd-sh/virtax/issues/3052) and [0.1.28](https://github.com/boxd-sh/virtax/issues/3051). | [What it uses of virtax](#what-it-uses-of-virtax), [unrun/vm.py](unrun/vm.py) |
| How hard the problem is | The kernel is replaced by an earlier one of itself in the middle of a cell, and Jupyter keeps its connection. The line that broke a loop is found although nothing watched the loop when it ran. | [What was hard](#what-was-hard), [how it works inside](docs/design.md), [unrun/search.py](unrun/search.py), [unrun/proxy.py](unrun/proxy.py) |
| How well it is built | Every push runs eleven suites on a real virtax, one of which installs everything with the commands on this page. [400 of 400 searches](#200-searches-for-the-line) named the right line, half of them in programs that unrun had never seen, [1,000 of 1,000 rewinds](#1000-rewinds-into-a-cell) into a cell came back right, and for each of [720 fixes](#120-tries-with-three-fixes-each) `%%try` said what a plain Python showed with that fix written into the program. Perfect counts [had hidden wrong answers before](docs/spike-results.md#what-no-count-had-found), so a test now makes 16,875 programs that are meant to mislead it, and checks the line and three fixes in each. A training in [PyTorch](#with-pytorch) is found and mended too. Limits and bad numbers are written down. | [The runs](https://github.com/victorjayeoba/unrun/actions/workflows/live.yml), [Tests](#tests), [Known limits](#known-limits) |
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

Jupyter thinks the proxy is the kernel. The proxy passes messages on, answers the `%` commands itself, asks virtax for points and machines, and swaps the machine behind it. The kernel is ipykernel with [one more message](unrun/guest.py), which says whether something still runs between cells and holds a copy at a line. JupyterLab needs no extension.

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
| Machines without egress | `%unrun loss > 10` runs up to three copies of the notebook at once. They cannot reach the internet, so no email is sent twice. The one that becomes the notebook gets that back while it runs |
| Copy-on-write memory | All kernels start from one point and share its memory until they write to it. In [an experiment](docs/spike-results.md#s2-what-a-branch-costs-in-memory), five more machines on one array of 2 GiB cost 624 MiB together. Python objects [share far less](#measurements). |
| A point of a machine in the middle of a line | `%%try loss > 10` holds a copy there and captures it. Every fix starts from that point, so all of them go on from the same memory, and each that holds is kept as a point of its own |
| Hibernate and wake | A notebook that is idle for ten minutes gives its memory back, and the next cell wakes it |
| Tunnels | Jupyter's five channels. The kernel listens only inside its own machine |
| Labels | Everything made for a kernel inherits its label, so all of it can be found and removed when something stopped halfway |
| Pool and totals | How much room is left, to give up older snapshots before the pool is full |

## What was hard

The experiments are in [docs/spike-results.md](docs/spike-results.md). Some came before the code, and some found out what was wrong with it.

- **When is a snapshot taken?** `machine.capture` returns in 3 to 6 ms, before the worker has done anything. A cell started then was inside the snapshot meant to come before it, [5 times out of 5](docs/spike-results.md#s4-when-the-snapshot-is-really-taken). The `point-captured` event is too early as well, also 5 of 5. The point's frozen disk turns ready just as the machine goes on, so unrun waits for that: 0 of 20. We observed this order, and virtax does not promise it.
- **Going back into a running cell.** The restored kernel wakes up in the middle of the loop, about to answer connections that no longer exist. The first thing it gets is an interrupt, before any question, so that [little of the loop runs again](docs/spike-results.md#how-long-a-rewind-into-a-cell-takes). The proxy closes the old cell in Jupyter itself. ipykernel [can lose an interrupt](docs/spike-results.md#how-long-a-rewind-into-a-cell-takes) that comes in the middle of a `print`, so the proxy listens and repeats it.
- **Finding the line that broke it.** The loop has already run, and nobody watched it. So copies of the machine run it again from its snapshots, and Python's own `sys.monitoring` judges the condition before each line. A copy that is held at a line is the same in every machine from that point, so what one finds after 2,184 lines, another reaches after 2,183 and stops. The two must have gone the same way through the code, or unrun says that it cannot tell. We [tried it 20 times](docs/spike-results.md#s23-back-to-the-line) before we built it.
- **The last time counts, not the first.** A loss often starts high and falls before it breaks. So a copy cannot stop at the first hit, and an older one has to tell whether the condition was true already when the next one begins.
- **Which `loss`?** A helper that scales its argument has one too, and so do a list comprehension, each call of a recursive function, and the cell from an hour ago. So unrun follows every one of them on its own, and a copy that began in the middle says [what it cannot know](docs/design.md#the-line-that-broke-it), and then a copy from an earlier snapshot decides.
- **A fix is always too late for the line that broke it.** The loss is measured there, and the step before has done the damage. Our first `%%try` threw every fix out as soon as the condition was true again, which in a real training is at once. Now a fix has until the end of the cell to bring the loss down, and `nan` does not count as down.
- **How far is far enough?** The copies share the processors with the notebook, so they are slower than it was, and time does not say when one has come to the end of its stretch. unrun compares places instead: the function, the line, and everything that counts up there. [Our count of 200 searches](docs/spike-results.md#what-the-count-of-200-searches-found) showed what else can go wrong.
- **Removing a point may free nothing.** Its layer stays in the machine's memory until virtax merges layers, by default [once there are more than eight](docs/spike-results.md#why-the-room-comes-back-late). So when unrun gives up points, it takes a few that live only for a moment, to reach that number.
- **A full pool looks like a dead kernel.** virtax holds a machine still while its snapshot waits for room, and a kernel that is silent for 15 seconds counts as dead. unrun looks how full the pool is before it asks for a snapshot. It gives up the old ones only after a few that live for a moment have shown that there is room for a new one.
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

This needs Python 3.11 or newer, virtax 0.1.30, and a cluster whose machines can reach Docker Hub and PyPI. Jupyter can run on Linux or macOS, not on Windows. No test covers this way: all of ours had Jupyter on the same server as virtax.

### In the notebook

Pick **Python 3 (unrun)** in the launcher. The first start on a cluster builds the machine every kernel starts from, which took about half a minute on a GitHub runner. The kernel is Python 3.12 with numpy and pandas, and `%pip install` adds the rest.

| Type | To |
| --- | --- |
| `%unrun` | go back to before the last cell, or take back the one that is running |
| `%unrun 3` | go back to before cell `[3]`, if that is one of the last 20 |
| `%unrun 30s` | go back 30 to 60 seconds, to the newest snapshot that is old enough, also into the middle of a cell |
| `%unrun loss > 10` | go back to just before the line that made this true, whichever cell it is in |
| `%%try loss > 10` and a fix on each line below | go on from before that line with each fix, side by side, and keep those that last as branches |
| `%branch fast` | try something else from here, on a branch of that name |
| `%switch main` | go to another branch, as you left it |
| `%tree` | see the branches and the snapshots you can go back to |

Each goes in a cell of its own. [docs/guide.md](docs/guide.md) says how they behave.

<div align="center">
<img src="docs/images/try.png" width="820" alt="A notebook whose loss is nan. The next cell is %%try loss > 10 with three fixes below it. Its table says that half the rate broke again at line 21, a tenth of the rate ended with a loss of 0.03958, and to stop the growth did not help. After %switch try-2 the kernel is at step 1800 with that loss." />

<sub><code>%%try</code> goes on from just before the line with three fixes. A tenth of the rate lasts, and <code>%switch try-2</code> makes that finished training the notebook. From <a href="https://github.com/victorjayeoba/unrun/actions/runs/53268314426">a recording on a real virtax</a>.</sub>

<img src="docs/images/rewind.png" width="820" alt="A notebook whose loss turns into nan at step 1500. The next cell is %unrun 10s, and after it step is 993 and the loss 0.37." />

<sub><code>%unrun 10s</code> brings back the kernel as it was 13 seconds earlier, inside the loop, at step 993. The <a href="tests/live/test_lab.py">live test</a> took this picture.</sub>

<img src="docs/images/branch.png" width="820" alt="A notebook that trains once, branches to try a high learning rate, switches back to main and tries a lower one there." />

<sub>Two learning rates from the same trained state. Each branch only knows its own runs.</sub>
</div>

### With PyTorch

The kernel has no GPU, so install the build without one: `%pip install torch --index-url https://download.pytorch.org/whl/cpu`. In [a live test](tests/live/test_tries.py) a notebook trains a small network with a `DataLoader`, momentum and a learning rate that grows by 2% in each step, until the loss is `nan`. Then it asks:

```
%%try loss > 10
optimizer.param_groups[0]['lr'] = 0.01; schedule.gamma = 1
schedule.gamma = 1
optimizer.param_groups[0]['lr'] /= 10
```

This came back after 34 seconds, in [this run](https://github.com/victorjayeoba/unrun/actions/runs/53279875679):

```
looking for the line, in copies from 8 snapshots
from just before it, inside cell 3
line 5: loss = nn.functional.mse_loss(model(x), y)
loss: 7.392, then 12.74
try-1   optimizer.param_groups[0]['lr'] = 0.0...   loss: 0.05156     ended, 15 s
try-2   schedule.gamma = 1                         loss: 2.056e+13   still loss > 10 at the end, 15 s
try-3   optimizer.param_groups[0]['lr'] /= 10      loss: 18.56       loss > 10 again, line 5, 12 s
%switch try-1 goes on from there. Your notebook is as it was
```

After `%switch try-1` all 300 losses are, to the last bit, those of the same program with that fix written into it.

## What comes back

[Kishu](https://github.com/illinoisdata/kishu) is the closest thing to unrun's undo that we know of. It saves the variables of a notebook after each cell, runs in any Jupyter and needs no server. unrun saves the whole machine. The same ten cases went through both. In each, one cell makes something, the next one spoils it, and after an undo we ask for it again. We chose the cases, and [bench/correct.py](bench/correct.py) has them. One that we left out goes to Kishu: its saved variables are still there after the kernel is restarted, and with unrun nothing is.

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

Every answer is in [this run](https://github.com/victorjayeoba/unrun/actions/runs/53266110213).
<!-- /comparison -->

### 200 searches for the line

A program of one of six shapes (a loop, a function, a function that is called in each step, an array that is changed in place, a list that grows, a training that keeps both processors busy) takes random steps, and its value goes over a limit at some of them. Then it ends, still runs, is stopped, fails, or kills the kernel, and we ask unrun for the line. The same steps done again outside the machine say which one it was. A search counts as right only when it names that line, and when the kernel stands just before it with exactly the data of that moment. [bench/searches.py](bench/searches.py)

The closest thing to it that we know of is [whodunit](https://github.com/itssaharsh/whodunit), also from this hackathon, which finds the line in a C or C++ server. [The design page](docs/design.md#others-who-go-back) says how they differ.

<!-- searches -->
**200 of 200 were right**, on 10 servers with 10 in each notebook, in [this run](https://github.com/victorjayeoba/unrun/actions/runs/53278266928).

| The cell | Searches | Right | Half took less than | Slowest |
| --- | --- | --- | --- | --- |
| ended | 72 | 72 | 15.9 s | 31.3 s |
| was stopped | 50 | 50 | 16.2 s | 25.9 s |
| still ran | 40 | 40 | 14.2 s | 52.6 s |
| killed the kernel | 26 | 26 | 23.8 s | 38.1 s |
| failed | 12 | 12 | 12.2 s | 22.8 s |

In programs that no earlier round had seen, **200 of 200 were right**, on 10 servers with 10 in each notebook, in [this run](https://github.com/victorjayeoba/unrun/actions/runs/53278286998).
<!-- /searches -->

- **It took seven rounds.** The first got [57](https://github.com/victorjayeoba/unrun/actions/runs/52738680980), because a second search for the same condition never began. Then we made the programs harder, and the same 200 got [186](https://github.com/victorjayeoba/unrun/actions/runs/52746568278), [199](https://github.com/victorjayeoba/unrun/actions/runs/52754457677), [197](https://github.com/victorjayeoba/unrun/actions/runs/52759854877), [194](https://github.com/victorjayeoba/unrun/actions/runs/52770536734), [199](https://github.com/victorjayeoba/unrun/actions/runs/52776546727) and then [all 200](https://github.com/victorjayeoba/unrun/actions/runs/52785690921). [Every miss is explained](docs/spike-results.md#what-the-count-of-200-searches-found). Two of them were bugs that a user would have met: a stop could hit the cell after a search, and after a kernel had died unrun could name a line that never ran.
- **A perfect count was not enough.** All 400 searches had been right, and there were still programs for which unrun named a wrong line. Each of them had something else with the same name: an old `loss` from an earlier cell, one in a helper that scales it, one in a list comprehension. The tries below, two reviews and one more count found them. So now [a test](tests/unit/mixes.py) puts every two of 25 such things next to the real line, 16,875 programs in all, cuts each into pieces as a search does, and tries three fixes in it. A version with perfect counts gets [7,551 of them wrong](docs/spike-results.md#what-no-count-had-found), and this one none. The table shows the counts after that.

### 120 tries with three fixes each

A program of one of four shapes (a loop, a function that calls another, a function that is called in each step, a training with random batches) breaks at a step that nobody knows before, and its cell ends, fails or still runs. Then `%%try` gets three fixes: one that does nothing, and two of six others, of which some help, some help for a while, some do not, and some have a mistake in them. Beside the kernel, a plain Python that knows nothing of unrun runs the same program from its start, with the fix written into it. A try counts as right only when every row of the table says what happened there, with the same loss, when each branch holds exactly the data of that plain run, and when the notebook is as if nobody had tried anything. [bench/tries.py](bench/tries.py)

<!-- tries -->
**120 of 120 were right**, on 10 servers with 6 in each notebook, in [this run](https://github.com/victorjayeoba/unrun/actions/runs/53278266932).

| The cell | Tries | Right | Half took less than | Slowest |
| --- | --- | --- | --- | --- |
| still ran | 48 | 48 | 25.6 s | 30.2 s |
| ended | 44 | 44 | 17.5 s | 22.1 s |
| failed | 28 | 28 | 11.6 s | 17.4 s |

In programs that no earlier round had seen, **120 of 120 were right**, on 10 servers with 6 in each notebook, in [this run](https://github.com/victorjayeoba/unrun/actions/runs/53278283023).

All of them together had 720 fixes: 129 held, 185 broke again, 191 never recovered and 215 failed.
<!-- /tries -->

- **It took two rounds.** The first got [92](https://github.com/victorjayeoba/unrun/actions/runs/53263919522). All 28 misses were [an old `loss` from an earlier cell](docs/spike-results.md#what-the-count-of-120-tries-found), which was in `%unrun loss > 10` as well. The second got [all 120](https://github.com/victorjayeoba/unrun/actions/runs/53265487826).
- **Then a review found what the count could not.** [Six bugs](docs/spike-results.md#what-a-review-found-after-that), four of which gave wrong answers. Each has a test now that failed before. The table shows the count after [the last fix](docs/spike-results.md#what-no-count-had-found).

### 1,000 rewinds into a cell

A cell works in small steps, up to 100 a second. Each one adds to a list, writes to a random place in 32 MiB of memory, and adds to a file and to a database in memory. A third of the cells do that in a plain loop, a third in a function that catches every error, and a third spend most of their time in long calls into C. Then the cell still runs, has ended and we looked at its result, has spoiled its data and failed, or has killed the kernel, and we rewind into the middle of it. The same work done again outside the machine says what each part should be. Only the very last step may be half done, as with the stop button. Any other difference, a point newer than asked for, or no answer at all makes the rewind a wrong one. [bench/rewinds.py](bench/rewinds.py)

<!-- rewinds -->
**1,000 of 1,000 were right**, on 20 servers with 25 in each notebook, in [this run](https://github.com/victorjayeoba/unrun/actions/runs/53284698869).

| The cell | Rewinds | Right | Half took less than | Slowest |
| --- | --- | --- | --- | --- |
| still ran | 572 | 572 | 0.75 s | 3.04 s |
| ended, and its result was looked at | 159 | 159 | 0.82 s | 3.76 s |
| killed the kernel | 139 | 139 | 0.74 s | 2.81 s |
| spoiled its data and failed | 130 | 130 | 0.80 s | 2.26 s |

We rewound 3 more notebooks 60 times each. In all of them the first 33 were right.
<!-- /rewinds -->

- **It took five rounds.** A try with 30 found the first bug. The rounds of 1,000 after it got [948](https://github.com/victorjayeoba/unrun/actions/runs/52588292309), because unrun stopped taking snapshots inside cells after about 17 rewinds of a notebook, and [996](https://github.com/victorjayeoba/unrun/actions/runs/52599969541). None brought back wrong data: unrun went to before the cell instead of into it, and once to a moment 0.15 seconds newer than asked for. After those bugs were fixed it was [all 1,000](https://github.com/victorjayeoba/unrun/actions/runs/52608476533).
- **Then we made it harder,** with two more kinds of loop and a look at the result before going back. That got [998](https://github.com/victorjayeoba/unrun/actions/runs/52759862013). Both misses were mistakes of the script that counts, which took a message of unrun for a number. The next 1,000 [were right](https://github.com/victorjayeoba/unrun/actions/runs/52785696048).
- **On virtax 0.1.30 the same 1,000 got [996](https://github.com/victorjayeoba/unrun/actions/runs/53279910464).** After about 25 rewinds half of the server's room was in use, and unrun gave up its old snapshots at the next cell, as it should. In three notebooks that cell only looked at the result of the one before, and then there was no way back into it. That is what a user does with a loss. The fourth miss was the script's, which had lost count after the third. Now unrun waits for one more cell. The table shows the count after that.
- **A notebook like this one has room for 30 to 35 rewinds.** Then virtax's pool is too full for snapshots inside cells, and `%unrun 10s` goes back to before the cell and says so. When that would take back much more than you asked for, it does nothing and names the command that does. A restart of the kernel gives the room back. So we counted 25 in each notebook, and the three red jobs of the run are the ones with 60. After a refusal the cell runs on, and the script's next tries wait behind it: those are the lines that say `Empty` in [the raw results](bench/results/one-notebook).
- **A killed kernel can take 31 seconds to come back.** When its newest snapshot is from just before the end, it dies again. unrun notices after 30 seconds and takes the one before. That happened 8 times in [the third round](https://github.com/victorjayeoba/unrun/actions/runs/52608476533) and never in the last.

## Measurements

These are from GitHub's free runners, which are virtual machines themselves. virtax is made for real servers, and we have not measured it on one.

<!-- numbers -->
| | Median | Worst | Times |
| --- | --- | --- | --- |
| A small cell, in the same machine without unrun | 0.007 s | 0.008 s | 30 |
| A small cell | 0.35 s | 0.45 s | 30 |
| A small cell behind one that made 500 MiB of data | 0.74 s | 0.80 s | 6 |
| Rewriting 500 MiB, without unrun | 0.026 s | 0.029 s | 6 |
| Rewriting 500 MiB | 9.89 s | 10.2 s | 6 |
| Making 500 MiB of new data, without unrun | 4.87 s | 5.95 s | 4 |
| Making 500 MiB of new data | 7.55 s | 7.69 s | 4 |
| A training loop, without unrun | 206 steps/s | 197 steps/s | 3 |
| A training loop | 196 steps/s | 195 steps/s | 3 |
| `%unrun` | 0.39 s | 0.42 s | 10 |
| `%unrun` with 1 GiB of data | 0.51 s | 0.56 s | 10 |
| `%unrun` of a cell that still runs | 0.39 s | 0.45 s | 5 |
| `%unrun 1s` into a cell that still runs | 2.15 s | 3.74 s | 5 |
| `%branch` | 0.35 s | 0.51 s | 20 |
| `%switch` | 0.60 s | 1.24 s | 20 |
| A cell that reads one number of 1 GiB, after the machine slept | 0.69 s | 0.74 s | 4 |
| Memory that sleep gave back | 1856 MiB | 1793 MiB | 4 |
| Memory of 8 more kernels that read one array of 512 MiB | 406 MiB | 406 MiB | 1 |
| Memory of 8 more kernels that read 512 MiB of Python objects | 4789 MiB | 4789 MiB | 1 |

virtax 0.1.30 on one server with 4 CPUs and 16 GiB, which is itself inside a virtual machine, in [this run](https://github.com/victorjayeoba/unrun/actions/runs/53266110213): cells on AMD EPYC 7763 64-Core Processor, inside on AMD EPYC 7763 64-Core Processor, undo on AMD EPYC 9V74 80-Core Processor, branch on Intel(R) Xeon(R) 6973P-C, sleep on AMD EPYC 9V74 80-Core Processor, forks on INTEL(R) XEON(R) PLATINUM 8573C.
<!-- /numbers -->

Making new data took between 7.3 and 7.7 seconds in all four cells. On virtax 0.1.27 and another CPU it was [8.3 to 22.1](https://github.com/victorjayeoba/unrun/actions/runs/52741592495). The cell after sleep reads one number. One that reads all of its data waits until virtax has it back in memory: [5.1 to 5.7 s for 2 GiB](docs/spike-results.md#s13-two-ways-to-leave-a-kernel-and-come-back). For the same reason `%unrun 1s` is slower here than in the 1,000 rewinds above, because this training loop uses all of its 32 MB in every step.

The last two rows start machines side by side to measure what they share, which unrun does not do with branches.

[bench/run.py](bench/run.py) measured these, [bench/results](bench/results) has every sample, and a test fails when this table says anything else. GitHub's servers are not alike, so compare rows only where the CPU is the same: `%branch` took 0.16 seconds in [one run](https://github.com/victorjayeoba/unrun/actions/runs/52526347394) and 0.39 in [another](https://github.com/victorjayeoba/unrun/actions/runs/52521043940).

[An earlier run](https://github.com/victorjayeoba/unrun/actions/runs/52530055412) got a faster server for the cells: a small cell took 0.24 s, and rewriting 500 MiB took 6.4 s. In [another](https://github.com/victorjayeoba/unrun/actions/runs/52548093460), one `%branch` of the twenty took 10.6 s, for the reason under [Speed and room](#known-limits).

## Known limits

**What you can lose**

- **Restarting the kernel or stopping Jupyter deletes the machine and its disk.** Saved models, downloads and installed packages go with it. Copy out what you want to keep.
- There is no redo. Make a `%branch` first if you may want the present back.
- Undo reaches back 20 cells on each branch.
- A kernel that dies in the very seconds in which its older snapshots are given up cannot be brought back.

**Speed and room**

- Every small cell takes about a third of a second longer, which adds up in "Run all", and the training loop we measured ran 5% slower.
- A cell that changes or makes much data is slower still, 10 seconds against 0.03 for rewriting 500 MiB. The first write to each piece of memory after a snapshot costs extra. On nested servers like ours virtax 0.1.26 made it 2.6 to 5 times slower than 0.1.25 where nothing had read the memory since ([our report](https://github.com/boxd-sh/virtax/issues/3051)). On 0.1.30, which has the fix, [it is as it was](https://github.com/victorjayeoba/unrun/actions/runs/53264379524).
- A cell that writes files keeps about 100 MiB of virtax's pool until the kernel restarts, because virtax does not merge the layers of a disk yet ([our report](https://github.com/boxd-sh/virtax/issues/3053)). Sleep and going back give a part of it back.
- A new branch keeps [about 500 MiB of the pool](docs/spike-results.md#s17-branches-made-quickly), so some forty of them fill one of 32 GiB. After that cells go on without new snapshots, the ones you have stay, and unrun says so. It looks at the room before each snapshot, because one taken while the kernel's disk waited for room held the kernel still until virtax 0.1.27 ([our report](https://github.com/boxd-sh/virtax/issues/3052)).
- unrun cannot tell its snapshots from other data. When more than half of the server's room is in use as a cell begins, by anyone, there are no snapshots inside it until there is room again, and a kernel whose own share has grown gives up its older ones. It says both. Only right after a cell with snapshots inside it waits for one more cell, so that you can look at the result first. Giving them up waits up to 10 seconds for the room to come back, and in vain when it is other branches that hold it.

virtax's developers confirmed all three reports. Two are fixed, in 0.1.27 and 0.1.28.

**Going back**

- Only the machine goes back. An email that a cell sent stays sent, a row in a database elsewhere stays there, and connections to the outside are dead after an undo.
- `%unrun loss > 10` runs the code again, so it takes about as long as the stretch it has to look through, and longer when the copies share the processors with the notebook: 26 to 88 seconds in our recordings, for trainings of 42 to 78 seconds on a server with 4 CPUs. A loop that counts nothing, neither in a number nor in a list, gives unrun no way to see how far a slow copy has come, and it may miss the end of it. Code that does something else the second time cannot be searched, and [the guide](docs/guide.md#back-to-the-line-that-broke-it) says what that means for downloads.
- `%%try` needs the same, and then the rest of the cell for each fix. All of them run at once, up to eight, and share the processors. Each that holds is a branch and keeps as much room as one, until the next `%%try`.
- A rewound loop usually runs on for 0.1 to 0.2 seconds before it stops, 0.44 at most in the 1,000 rewinds above, and for one to five when the first interrupt gets lost. One step can be half done, as with the stop button.
- There is no snapshot while one long call into C code holds Python.
- The machine's clock does not go back, so code that measures time sees a jump.

**In general**

- A kernel has 2 CPUs and 2 GiB of memory, which is fixed for now, and no GPU.
- The kernel sees the disk of its machine, not the folder your notebook is in. Load data in a cell, and undo covers those files too.
- One branch runs at a time, and a branch you have made or been on cannot be deleted.
- All kernels of a cluster share one virtax network. A server that a cell starts can be reached from other notebooks' machines, and also from the copies of a search, which would call it a second time.
- When the server loses power, what unrun made stays in virtax. All of it has the label `unrun-kernel`, but nothing removes it on its own.
- It has run on clusters of one server only. While virtax's control node is away, cells wait. After about 15 seconds the kernel counts as dead, and `%unrun` brings it back once virtax is there again.

## Tests

- **On real virtax:** 52 tests in ten suites, each suite on a fresh GitHub runner, for every push. They train a model and rewind it, find the line that broke it, try fixes from there, do the same with PyTorch, kill kernels, restart virtax's control plane, run until snapshots have to be given up, click through JupyterLab, and check after each test that no machine, point or disk is left. [tests/live](tests/live)
- **This page:** [one more suite](tests/live/test_readme.py) runs the commands under "On a fresh server" as they are written here, on a GitHub runner without virtax and without package lists, and then undoes a cell in JupyterLab.
- **Without virtax:** 509 tests with a stand-in for virtax, most of them with real ipykernels. [One](tests/unit/test_random.py) plays random games of cells, undos, branches, crashes and failures of virtax, and compares what the user sees with a simple model. [tests/unit](tests/unit)
- **The page to try:** [a test in Chrome](tests/page/test_page.py) presses every button, at the size of a desktop and of a phone, and compares what the page shows with [the recording](docs/recording.json).

```bash
uv sync
uv run pytest -n 3
```

The numbers on this page come from [the raw results](bench/results) of the linked runs. This compares them, needs nothing but Python, and runs at every push:

```bash
python3 bench/table.py --check
```

## Find your way

```
unrun/proxy.py         stands between Jupyter and the kernel, and does the work
unrun/search.py        finds the line that made a condition true, in copies
unrun/tries.py         goes on from there with several fixes
unrun/guest.py         the part inside the kernel, which can hold it at a line
unrun/vm.py            all calls to virtax
unrun/tree.py          the points and branches, and which ones to keep
unrun/magics.py        the % commands
unrun/wire.py          Jupyter's messages, signed
unrun/provisioner.py   how Jupyter starts and stops all of this
spikes/                the experiments behind the decisions
bench/                 the measurements above
docs/design.md         how it works inside, and why like that
docs/index.html        the page to try in the browser
docs/scene.js          its rail, ball and blocks, in Three.js
```

## Licence

[MIT](LICENSE)
