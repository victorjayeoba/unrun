# What virtax points can do for a live Python kernel

Measured to decide what to build: s1 to s10 on 28 December 2026, before any of unrun was written, s11 to s22 on 29 December and s23 on 30 December. s1 to s14 ran on virtax 0.1.25. From s15 on each section names its version, because 0.1.26 and 0.1.27 came out in between.

**Host:** free GitHub-hosted `ubuntu-26.04` runners, 4 vCPU and 15 GiB of memory, kernel 7.0, virtax installed on one node. The runners are virtual machines themselves, so every number is nested. Each test had a fresh runner, some AMD EPYC and some Intel Xeon, so compare numbers inside a table and not between tables. Every test ran once unless a row says otherwise.

The runs: [s1 to s7](https://github.com/victorjayeoba/unrun/actions/runs/52339373904), and later ones for [s2](https://github.com/victorjayeoba/unrun/actions/runs/52341208868), [s4 and s5b](https://github.com/victorjayeoba/unrun/actions/runs/52341503310), [s5a](https://github.com/victorjayeoba/unrun/actions/runs/52340567585), [s8](https://github.com/victorjayeoba/unrun/actions/runs/52340833180), [s9](https://github.com/victorjayeoba/unrun/actions/runs/52342037447), [s10](https://github.com/victorjayeoba/unrun/actions/runs/52342372783), [s11](https://github.com/victorjayeoba/unrun/actions/runs/52476698880), [s12](https://github.com/victorjayeoba/unrun/actions/runs/52477527112), [s13 and s14](https://github.com/victorjayeoba/unrun/actions/runs/52500828448), s15 on 0.1.25 ([1](https://github.com/victorjayeoba/unrun/actions/runs/52515530499), [2](https://github.com/victorjayeoba/unrun/actions/runs/52517022162), [3](https://github.com/victorjayeoba/unrun/actions/runs/52517034218)) and on 0.1.26 ([1](https://github.com/victorjayeoba/unrun/actions/runs/52518938311), [2](https://github.com/victorjayeoba/unrun/actions/runs/52521044118), [3](https://github.com/victorjayeoba/unrun/actions/runs/52521051166), [4](https://github.com/victorjayeoba/unrun/actions/runs/52521057836)), s16 on [0.1.25](https://github.com/victorjayeoba/unrun/actions/runs/52522695295) and [0.1.26](https://github.com/victorjayeoba/unrun/actions/runs/52522688943), [s17](https://github.com/victorjayeoba/unrun/actions/runs/52520479996), s18 ([1](https://github.com/victorjayeoba/unrun/actions/runs/52521727539), [2](https://github.com/victorjayeoba/unrun/actions/runs/52521733454)), [s19](https://github.com/victorjayeoba/unrun/actions/runs/52521972350), s20 ([1](https://github.com/victorjayeoba/unrun/actions/runs/52523940645), [2](https://github.com/victorjayeoba/unrun/actions/runs/52523952398)), s21 on 0.1.25 ([1](https://github.com/victorjayeoba/unrun/actions/runs/52523946807), [2](https://github.com/victorjayeoba/unrun/actions/runs/52523958305)) and on 0.1.26 (the two of s20), s22 ([1](https://github.com/victorjayeoba/unrun/actions/runs/52525301488), [2](https://github.com/victorjayeoba/unrun/actions/runs/52525307102)), and [s23](https://github.com/victorjayeoba/unrun/actions/runs/52729333754).

To repeat them: start the `spikes` workflow by hand, or run `python spikes/run.py s3` on a host that has virtax.

## Decisions

| Question | Decision | Why |
|---|---|---|
| Can a kernel go back in time? | Yes | s3: memory, a half-used generator and all five Jupyter channels came back, 0.49 s from asking to an answer |
| Rewind to the middle of a running cell? | Go | s6: the cell went on running in the restored kernel, and an interrupt left its variables usable |
| How does Jupyter reach the kernel? | virtax tunnels, no public ports | s3: a heartbeat takes 0.9 ms |
| When may the next cell start? | As soon as the disk in `point.disks` is ready, usually 0.2 s after a small cell and about 0.6 s per GiB of new data | s4: 0 of 20 snapshots had the next cell in them. When `machine.capture` returned, 5 of 5 did. s8 shows why |
| How often to take a point inside a cell? | Every 10 s, within a budget. When the budget is used up, drop every mid-cell point and start again | s5: the cell keeps 94.5% of its speed, but room runs out. s10 to s12: room comes back when they all go together, and only once virtax merges the layers they left |
| How many points to keep? | 20 per branch, and all but the state of now go when points hold half of the memory | s7: 89 were held at once and the oldest still started. What ran out was room in the pool. s14: removing only the older ones frees nothing |
| Are branches cheap? | Yes | s2: five more kernels on the same 2 GiB cost 255 MiB together |
| Where does IPython keep its history? | In memory | s19: on the disk it cost about 155 MiB of the pool for every cell, and removing the points did not give that back |
| Which version of virtax? | 0.1.27, and 0.1.26 before it | 0.1.27 fixed the stall that s16 found, and all our tests pass on it. s16 and s21, for 0.1.26: the stall of 1 to 4 s that every 30th small cell had is gone, and reading and rewriting are faster. Making much new data is slower, and the README says so |
| What when the pool is full? | Take no snapshot, and say so | s16: virtax holds the machine still until there is room, and unrun took its kernel for dead |
| How do we ask whether a kernel is there? | With IPython's tip of the day turned off | s22: each question drew one of the user's random numbers |
| What becomes of a branch that is left? | Its last point stays, its machine goes | s13: coming back takes as long as waking a hibernated machine, and leaving is faster |

## s1: how long a capture holds the kernel still

The kernel's heartbeat, asked for again and again from the host. The longest answer is the pause as Jupyter would feel it.

| New data since the last point | Longest heartbeat, first point | Until ready | Longest heartbeat, second point | Until ready |
|---|---|---|---|---|
| 1 GiB | 797 ms | 10.4 s | 42 ms | 155 ms |
| 2 GiB | 1,018 ms | 12.9 s | 88 ms | 153 ms |
| 4 GiB | 2,064 ms | 24.7 s | 78 ms | 158 ms |

With no capture the longest was 4 to 46 ms. What costs time is memory written since the last point, not memory held.

## s2: what a branch costs in memory

Machines started from one point of a kernel holding 2 GiB of random bytes. Each then read all of it.

| Machines from the point | Start | First read of the 2 GiB | Second read | Memory of all machine processes (Pss) | Host memory available |
|---|---|---|---|---|---|
| 0 (the original) | | 5.5 s | 0.8 s | 2,569 MiB | 11,072 MiB |
| 1 | 107 ms | 6.5 s | 0.7 s | 2,614 MiB | 10,935 MiB |
| 2 | 96 ms | 6.6 s | 0.7 s | 2,665 MiB | 10,813 MiB |
| 3 | 106 ms | 6.6 s | 0.7 s | 2,715 MiB | 10,665 MiB |
| 4 | 99 ms | 6.5 s | 0.7 s | 2,770 MiB | 10,550 MiB |
| 5 | 104 ms | 6.6 s | 0.7 s | 2,824 MiB | 10,448 MiB |

Five cost 255 MiB in their processes. By the host's own count, which includes what is outside those processes, they cost 624 MiB. An earlier run gave 248 and 540 MiB. The data was one numpy array. Plain Python objects should share less, because reading one writes its reference count, and that is not measured yet.

The slow first read is not the price of a branch: the original pays it too, after its point. See s9.

## s3: a restored kernel

| | |
|---|---|
| A variable changed after the point | back to its old value |
| A generator advanced after the point | continues from where it was |
| `kernel_info` on control, heartbeat, execute with its output | all answer |
| Start from the point | 262 ms |
| Connect and get the first answer | 132 ms |
| Whole undo, from asking to the value of a cell | 489 ms |

## s4: when the snapshot is really taken

A cell sets `x = 'before'` and writes 256 MiB, a capture is asked for, and after some wait the next cell sets `x = 'after'`.

| The next cell waits for | Wait | Snapshots that had `'after'` in them |
|---|---|---|
| `machine.capture` to return | 3 to 6 ms | 5 of 5 |
| the `point-captured` event | 4 to 109 ms | 5 of 5 |
| the point to be ready | 670 to 747 ms | 0 of 5 |
| the point's disk to be ready | 179 to 255 ms in 17 of 20, 2.6 to 2.9 s in 3 | 0 of 20 |

The first two only say that the cluster has agreed to the capture. The worker takes it a little later, so a cell started on either ends up inside the snapshot that was meant to come before it.

The three long waits are probably the SDK's: `disk.ready` follows events and looks for itself only every 3 seconds, so an event it misses costs that long. unrun will ask for the disk's state itself instead.

## s5: points while a cell is busy

A thread in the kernel rewrites one large array at 100 MB a second, round and round, and only the last six points are kept.

**s5a, 1000 MiB rewritten, a point every 10 s for two minutes**

| | |
|---|---|
| Speed of the loop | 100 MB/s before, 94.5 MB/s with points |
| Until each point was ready | 4.6 s for the first, then 2.7 to 2.9 s |
| Host memory available | 11.6 GiB after the first point, 1.8 GiB after the twelfth |
| Pool used | 2.1 GiB after the first point, 13.3 GiB after the twelfth |

Removing old points did not give their memory back while the machine ran on. An earlier run that kept all twelve died without a result. GitHub has no log of it, so running out of memory is the likely cause and not a proven one.

**s5b, 200 MiB rewritten, a point every 3 s, thirty points**

| | After 1 point | After 10 | After 20 | After 30 |
|---|---|---|---|---|
| Host memory available | 12.5 GiB | 10.7 GiB | 8.6 GiB | 6.6 GiB |
| Pool used | 1.4 GiB | 4.4 GiB | 6.9 GiB | 9.6 GiB |

It does not level off: each point costs about what the cell rewrote since the last one, in memory and in the pool, kept or not. The loop ran at 97.2 MB/s, against 101 before.

## s6: from the middle of a cell

A cell counts in a loop and appends every number to a list. A point is taken while it runs, and a machine is started from it.

| | |
|---|---|
| Counter when the capture was asked for, and once it was ready | 550, 1150 |
| Counter in the restored machine, and one second later | 600, 800 |
| Counter after an interrupt | 807, and the list has every number up to it |
| From the interrupt to an answer | 733 ms |

## s7: how many points

| | Reached | What happened |
|---|---|---|
| A point after each cell, all kept | 89 | The pool was full: 32 GiB, of which virtax keeps 8 free. About 270 MiB a point for cells that change one variable, much of it IPython's history, as s19 found later |
| A point after each cell, the last 20 kept | 100 of 100 | The first took 1.4 s. Of the other nine recorded (the first five and the last five), 275 to 367 ms a cell. The oldest point still started |
| Undo after undo, each from the machine before | 80 of 80 | Of the ten recorded, eight took 297 to 359 ms and two took 3.2 and 3.5 s |

virtax's host module allows 64 layers of memory. One machine was captured 89 and another 100 times without meeting that limit, so the worker must merge layers while points still hold them.

## s8: the instant of the snapshot

A thread in the kernel notes the time every millisecond. The last note that a machine from the point shares with the original is the instant of the snapshot. The original's next note shows how long it was paused.

| New data since the last point | Snapshot taken | Paused for | The point's disk is ready | The point is ready |
|---|---|---|---|---|
| only the kernel itself, its first point | 7 ms | 305 ms | 285 ms | 1,563 ms |
| 1 GiB | 12 ms | 598 ms | 614 ms | 3,321 ms |
| 2 GiB | 14 ms | 1,199 ms | 1,228 ms | 6,752 ms |

All times count from the call to `machine.capture`. The snapshot is taken at the start of the pause, and the frozen disk in `point.disks` turns ready as the pause ends, long before the point itself does.

## s9: reading data after a point

A kernel holding 2 GiB that do not change reads all of it three times after each point.

| Points taken so far | First read | Second | Third |
|---|---|---|---|
| 0 | 0.77 s | 0.84 s | 0.78 s |
| 1 | 5.62 s | 0.82 s | 0.80 s |
| 2 | 1.12 s | 0.81 s | 0.80 s |
| 3 | 1.08 s | 0.87 s | 0.85 s |
| 4 | 1.15 s | 0.87 s | 0.86 s |

New data is slow to read once, after the first point that holds it. After that a point adds about 0.3 s to the next read of 2 GiB.

## s10: getting the room back

A cell rewrites 200 MiB at 100 MB/s while twelve points are taken and kept.

| After | Host memory available | Pool used |
|---|---|---|
| the start | 12.9 GiB | 0.4 GiB |
| twelve points | 10.2 GiB | 5.1 GiB |
| the cell stopped, 10 s | 10.2 GiB | 5.2 GiB |
| all twelve points removed, 10 s | 12.3 GiB | 1.8 GiB |
| hibernated, which took 1.1 s | 13.2 GiB | 2.2 GiB |
| woken, which took 0.2 s | 12.1 GiB | 2.1 GiB |
| the machine removed | 12.8 GiB | 0 |

## s11: getting the room back while an older point is kept

The same cell, three rounds of ten points, all ten removed after each round. The machine runs on.

| | Pool used, ten points | 3 s after removing them | Host memory available, ten points | 10 s after removing them |
|---|---|---|---|---|
| An older point is kept, round 1 | 4,928 MiB | 1,984 MiB | 10,625 MiB | 12,242 MiB |
| round 2 | 5,376 MiB | 2,176 MiB | 10,315 MiB | 12,127 MiB |
| round 3 | 5,376 MiB | 2,176 MiB | 10,237 MiB | 12,464 MiB |
| No older point, round 1 | 3,968 MiB | 1,472 MiB | 11,069 MiB | 12,427 MiB |
| round 2 | 4,480 MiB | 1,856 MiB | 10,793 MiB | 12,255 MiB |
| round 3 | 4,608 MiB | 1,984 MiB | 10,750 MiB | 12,201 MiB |

So the point before the cell can stay. The use does not grow from round to round.

## s12: getting the room back after a long cell

Six points inside a cell and one after it.

| Removed | Pool used, before and after | Host memory available, before and after |
|---|---|---|
| only the six inside | 5,312 and 4,992 MiB, 3,712 and 3,392 MiB | 11,161 and 11,157 MiB, 11,785 and 11,783 MiB |
| all seven, and the last one taken again at once | 3,648 and 2,304 MiB, 6,464 and 5,184 MiB | 11,583 and 12,287 MiB, 10,323 and 10,986 MiB |
| all seven, and the last one taken again after 3 s | 4,480 and 3,328 MiB, 5,632 and 4,416 MiB | 11,457 and 12,026 MiB, 10,593 and 11,447 MiB |

Removing only the ones inside frees nothing, because the point after the cell stands on what they hold. Taking that one again took 48 to 991 ms.

## s13: two ways to leave a kernel and come back

A kernel holding 2 GiB, left and entered again three times each way. Leaving by a point means that the machine is removed once the point is stored, and coming back starts a new one from it.

| | Point | Hibernate and wake |
|---|---|---|
| Leaving | 278 to 327 ms | 452 to 824 ms |
| Coming back | 406 to 500 ms | 427 to 466 ms |
| Connecting to the kernel | 205 to 232 ms | 210 to 250 ms |
| First read of the 2 GiB | 5.3 to 5.5 s | 5.1 to 5.7 s |
| Second read | 0.65 to 0.68 s | 0.65 to 0.70 s |

Hibernating is a point too, one that virtax keeps for the machine alone. So `%switch` uses the points undo already has, and a kernel that is only idle is hibernated, because it stays the same machine.

## s14: getting the room of points after cells back

Twelve cells that each rewrite 300 MiB, with a point after each.

| | Pool used | Host memory available |
|---|---|---|
| Start | 512 MiB | 12,893 MiB |
| Twelve cells | 7,424 MiB | 9,299 MiB |
| The oldest six removed | 7,040 MiB | 9,299 MiB |
| All but the last removed | 7,104 MiB | 9,333 MiB |
| One more cell and point, and then all removed: after 3 s | 8,512 MiB | 13,073 MiB |
| after 10 s | 3,392 MiB | 13,074 MiB |

The newest point holds everything the older ones do, so the room comes back only when all go. The merge takes a few seconds and needs some room of its own first. A point taken before it is done would hold on to all of it, so unrun waits, and then takes the state of now again.

With that in place, twenty cells that rewrite 700 MiB each kept the pool between 18% and 57% of the memory in two runs. The earlier points were given up three and four times.

## s15: cells that touch much memory after a point

A kernel holding one array of 700 MiB. The times are the cell's own. Three runs on 0.1.25, four on 0.1.26, on four kinds of CPU.

| The cell | No point | After a point, 0.1.25 | After a point, 0.1.26 |
|---|---|---|---|
| rewrites it, `a += 1` | 0.03 to 0.10 s | 12.1 to 15.7 s | 8.6 to 13.0 s |
| rewrites it while the point is still being stored | | 12.3 to 16.1 s | 9.2 to 12.5 s |
| rewrites it once more | | under 0.1 s | under 0.1 s |
| reads it, `a.sum()` | 0.21 to 0.34 s | 1.3 to 2.6 s | 0.5 to 0.7 s |
| makes another, `b = a + 1` | 2.5 to 4.7 s | 4.3 to 7.5 s | 24.3 to 38.1 s |

700 MiB are 179,200 pages of memory, and the first write to each after a point has to leave the machine once. At 10 to 12 s that is about 60 µs a page. Our hosts are virtual machines themselves, where leaving a machine is known to be slow, and we have not measured this on bare metal.

## s16: how many snapshots one machine can take

A small cell and a snapshot, over and over, with the last 20 points kept. IPython's history was on the disk.

| | Snapshots until one did not come | Median |
|---|---|---|
| 0.1.25, one after the other | 154 | 55 ms |
| 0.1.25, one a second | 154 | 54 ms |
| 0.1.26, one after the other | 156 | 60 ms |
| 0.1.26, one a second | 156 | 67 ms |

virtax says why: the machine's disk waits for room in the pool, which has less than the 8 GiB free that it keeps. Until points are removed the machine stands still, and it goes on when they are. s19 shows what had filled the pool.

In some runs on 0.1.25 every thirtieth snapshot also took 1.3 to 3.2 s. On 0.1.26 we have not seen that.

## s17: branches made quickly

`%branch` and `%switch` back, 45 times, on 0.1.26. Every snapshot after the first took 28 to 124 ms. The pool grew by about 500 MiB each time, because every branch keeps its points, and held 22.7 GiB in the end. virtax keeps 8 of the 32 GiB free, so a few more would have filled it.

## s18: is a restored kernel the same everywhere?

Machines from one point compared with the kernel it was taken of, page by page, on 0.1.26 in two runs. Of 240 comparisons of an array of 512 MiB and 40 of Python objects none was wrong.

## s19: what fills the pool

150 cells that each set one variable, with the last 20 points kept, on 0.1.26.

| | IPython's history on the disk | In memory |
|---|---|---|
| Pool used at the start | 576 MiB | 576 MiB |
| after 30 cells | 8,064 MiB | 4,608 MiB |
| after 70 | 13,952 MiB | 5,376 MiB |
| after 150 | 23,744 MiB | 5,440 MiB |
| all points removed | 20,608 MiB | 2,304 MiB |
| Host memory available, start and end | 13,045 and 12,811 MiB | 13,051 and 12,920 MiB |

IPython writes each cell to its history file, so every point got a layer of the disk of its own. The pool gives out 64 MiB at a time, and virtax keeps the layers of a disk for as long as the machine is there. unrun now starts the kernel with its history in memory.

The host's memory hardly moved in either case: the pool counts 64 MiB for a layer that holds much less. So unrun no longer takes the pool's figure for the memory that points hold when less than that is in use altogether.

## s20: cells that write files

25 cells that each write a small file, with a point after each, on 0.1.26 in two runs.

| Pool used | Run 1 | Run 2 |
|---|---|---|
| At the start | 576 MiB | 576 MiB |
| After 25 cells | 4,992 MiB | 4,480 MiB |
| All but the last point removed | 3,456 MiB | 2,944 MiB |
| Going on in a new machine from that point | 1,984 MiB | 1,472 MiB |
| 25 cells more | 5,376 MiB | 4,864 MiB |
| All points removed and hibernated | 2,304 MiB | 1,792 MiB |
| The machine removed | 0 | 0 |

Files do what the history did, and there we cannot help it. Going back, changing branches and sleep each give part of the room back.

## s21: making 500 MiB of new data

| | 0.1.25, two runs | 0.1.26, two runs |
|---|---|---|
| Memory never used before, no point | 1.8 and 2.0 s | 2.2 and 2.6 s |
| Memory used and freed, no point | 0.2 and 0.8 s | 0.7 and 1.0 s |
| Never used, after a stored point | 2.1 to 2.9 s | 3.6 to 6.7 s |
| Used and freed, after a stored point | 2.2 to 3.1 s | 3.2 to 7.1 s |
| Used and freed, while a point is being stored | 2.5 and 3.0 s | 19.5 and 21.0 s |

The same shows in a notebook with unrun, in the `cells` benchmark. Without unrun, making the data took a median of 4.2 to 5.6 s on either version.

| | 0.1.25, [two runs](https://github.com/victorjayeoba/unrun/actions/runs/52526857297) | 0.1.26, [two runs](https://github.com/victorjayeoba/unrun/actions/runs/52526863614), [one more](https://github.com/victorjayeoba/unrun/actions/runs/52526347394) and [the README's](https://github.com/victorjayeoba/unrun/actions/runs/52530055412) |
|---|---|---|
| Making 500 MiB, median and worst | 6.1 and 7.7 s, 7.8 s | 10.2 to 16.0 s, 22.8 s |
| Rewriting 500 MiB, median | 8.7 and 8.8 s | 6.4 to 8.4 s |
| A small cell, median and worst | 0.13 and 0.24 s, 3.6 s | 0.24 to 0.31 s, 0.7 s |

Right after the cell that made the 500 MiB, one small cell in 24 took 2.3 s on 0.1.26. The others took at most 1.0 s.

## s22: random numbers

A kernel with `random.seed(0)`, a point, and three machines from it, on 0.1.26 in two runs. The state of Python's random numbers was the same before and after the snapshot, and different in every restored kernel, by the same amount each time.

It was not the restore. unrun asks a kernel with `kernel_info_request` whether it is there, the answer has IPython's banner in it, and the banner ends in a tip that IPython picks with `random.choice`. JupyterLab asks the same when it connects. In a plain kernel on a Mac, one request turns the next number after `random.seed(0); random.random()` from 0.758 into 0.040.

unrun asks before every snapshot inside a cell too, so a long simulation with a fixed seed would have given another result than without unrun. The kernel now starts with `--InteractiveShell.enable_tip=False`.

## s23: back to the line

A training loop with numpy breaks at step 251: its loss goes over 10. A point is taken 0.4 to 1.75 s after it began. Then two machines start from that point, without a network. The first judges `loss > 10` before every line and says after how many lines it was true. The second runs one line less and stops. On virtax 0.1.27, ten times on each of two servers.

| | Intel Xeon 6973P-C | AMD EPYC 7763 |
|---|---|---|
| Stopped at step 250, with every digit of its loss | 10 of 10 | 10 of 10 |
| Both copies went the same way through the code | 10 of 10 | 10 of 10 |
| Lines until it was found | 1,666 to 2,184 | 1,984 to 2,254 |
| A copy starts and is held at a line, median | 0.67 s | 0.62 s |
| The first copy runs until the line is found, median | 7.5 s | 15.8 s |
| The second runs to the line before it, median | 6.3 s | 14.3 s |
| Giving the second its network back | 0.01 s at most | 0.01 s at most |

No copy reached an address outside while it was cut off, and every one did after it was let out.

So the search works, and its price is the time that the code needs once more. unrun runs several copies at once, each from another point, so that a long training is not run again from its start.

## What the count of 200 searches found

[bench/searches.py](../bench/searches.py) asks for the line 200 times, on ten servers. After the first round we made it harder, with a training that keeps the processors busy and cells that are stopped. From the second round on the 200 programs are the same.

| Round | Right | What was wrong |
|---|---|---|
| [1](https://github.com/victorjayeoba/unrun/actions/runs/52738680980) | 57 | The helper in the kernel took the second search for the same condition for a repeat of the first, so it never began, and the searches after it in that notebook failed too |
| [2](https://github.com/victorjayeoba/unrun/actions/runs/52746568278) | 186 | See below |
| [3](https://github.com/victorjayeoba/unrun/actions/runs/52754457677) | 199 | The answer was right, and the cell after it was stopped, as in two of the second round |
| [4](https://github.com/victorjayeoba/unrun/actions/runs/52759854877) | 197 | The same once more, for what we had taken for its cause was not it. And two copies did not know the place where the notebook was stopped |
| [5](https://github.com/victorjayeoba/unrun/actions/runs/52770536734) | 194 | Two notebooks got the slowest kind of server, where a training took longer than our script waited. That made five of the six. In the sixth the kernel had died and unrun had refused the next cell, but then searched that one, and named a line that never ran |
| [6](https://github.com/victorjayeoba/unrun/actions/runs/52776546727) | 199 | The cell after a right answer was stopped again. We had made what unrun does after a cell safe from a stop, but not the moment before it. This time we sent a stop at each line that runs between two cells: 14 of them left the search switched on. Now the next cell switches it off, and none does |
| [7](https://github.com/victorjayeoba/unrun/actions/runs/52785690921) | 200 | Nothing |

The same 200 programs in each round show whether a bug is fixed, but not whether we only fixed what those programs do. So the code of the seventh round also searched [200 programs that it had never seen](https://github.com/victorjayeoba/unrun/actions/runs/52789090433), with the seeds 41 to 50. All 200 were right.

The 14 of the second round:

| Misses | Why | Now |
|---|---|---|
| 5 | A copy went on a little after the end of its stretch, and the kernel died there as it had the first time. The searches after two of them had no kernel | A copy may die there |
| 3 | The value changed between the end of a stretch and the moment unrun looked | What was true counts from the end itself |
| 3 | Reading a running cell takes a moment, and the program had gone on in the middle of it | It is read until two readings say the same |
| 2 | The first error in a kernel takes a second to write. unrun took the cell for one that had not heard the stop and sent another. When that came while unrun was clearing up after the cell, the watch of the search stayed on and stopped the next cell. We understood this only after the fourth round | No stop gets into the clearing up, and unrun waits until a second one has come through |
| 1 | A function that `namedtuple` makes was taken for the user's | What has no file is a library's |

One of the 14 named a wrong line, and one answered for the cell before, because its own never ran in the dead kernel. In two the answer was right and the cell after it was stopped. The others gave no answer.

The hard part is how to know that a copy has come to the end of its stretch. Time does not say it: three copies share the processors with the notebook, so each is slower than the notebook was. unrun compares places instead. A place is the function, the line, and the numbers and lengths of lists that count up in it, and a copy is at the end when it comes by the place where the next stretch began. The notebook can be stopped anywhere, and the third to the fifth round showed three kinds of place that a copy never came by, because it only looked before each line: inside compiled code such as numpy's, just after a line was done, and on the way into a function. About 5,000 stops at random moments, without virtax, now all fall on places that a copy knows.

## What the count of 120 tries found

[bench/tries.py](../bench/tries.py) tries three fixes at a time and compares each with a plain Python that runs the same program from its start with that fix in it.

| Round | Right | What was wrong |
|---|---|---|
| [1](https://github.com/victorjayeoba/unrun/actions/runs/53263919522) | 92 | See below |
| [2](https://github.com/victorjayeoba/unrun/actions/runs/53265487826) | 120 | Nothing |

All 28 misses were in one of the three shapes, a training in a function:

```python
def train(chain, rate, loss, limit):
    for step in range(900):
        chain = turn(chain, step)
        loss = after(loss, rate, chain, limit)
```

`turn` has no `loss`, so in there the name means a global one, if there is any. In a notebook there often is: an earlier cell left it behind. When that was above 10, unrun took it for the loss of the training. So it threw out fixes that held, at the line that calls `turn`, or showed a loss that was not theirs. The search for the line had the same mistake. All of its 400 searches had been right, because none of those programs left such a global behind.

Python looks a name up in the function that runs, and unrun did the same. But what the condition means is the variable of the function that has one. Now a line is judged only where the names of the condition are that function's, or where no function that is running has them. Since then the 200 searches leave such a global behind as well, before about half of their functions.

## What a review found after that

Two more rounds of 120 on the next version, [one](https://github.com/victorjayeoba/unrun/actions/runs/53268310552) with the same programs and [one](https://github.com/victorjayeoba/unrun/actions/runs/53268372480) with new ones, were all right. Then a review with fresh eyes went through the code of `%%try`, and had to show each bug in a running kernel. There were six:

| Bug | What a user would have seen |
|---|---|
| A function that is called in each step has no `loss` of its own until it assigns one. Until then Python finds the global one, and so did unrun | A later step than the one that broke it, or a line that had nothing to do with it |
| When the snapshot was from the middle of the call that broke it, unrun forgot which function the fix was for | A fix that changed the `rate` of another function |
| The stop button and the limit of ten minutes waited for a fix that had led into a long call into C | A `%%try` that could not be stopped |
| Any `nan` counted as broken, also one that was in the data from the start | No fix that holds |
| The room that the copies took during a search in a running cell was counted as that of its snapshots | A red warning that they are gone, and no more rewind into that cell |
| A `loss` that exists only as an argument was never judged after the fix | "Still loss > 10 at the end" for each fix, also for one that held |

Each has a test that failed before. The first one was in `%unrun loss > 10` too, so both counts have a shape for it now, a function that is called in each step.

## What no count had found

The counts ran again on the version with those fixes, and we stopped them at the first [wrong search](https://github.com/victorjayeoba/unrun/actions/runs/53271957383). Its program calls a function in each step, and one snapshot was from between two calls. The copy that began there could not see how high the loss had been in the call before. It saw a high one, took it for new, and named a line 13 steps too late. Now such a copy says what it cannot know, and one from an earlier snapshot decides.

On the same day a second review found that the fix of the first bug above had made another one. A helper that divides the loss by 100 has a low `loss` of its own, so the next high one seemed to be new.

Three bugs in one place meant that the idea was wrong and not the details, so we wrote that part again. [The design page](design.md#the-line-that-broke-it) has what came out. We also stopped trusting the programs that we had thought of one at a time. [tests/unit/mixes.py](../tests/unit/mixes.py) has 25 things that can stand next to the real line and have a `loss` too, as a helper that scales it, a list comprehension, a recursive function, a generator or a thread. It puts every two of them into nine kinds of programs, with and without an old global one. That makes 16,875 programs. Each runs as a whole, and then cut into three pieces at random places, as snapshots cut it. And each goes on from its line with three fixes as in `%%try`: one that does nothing, one that helps, and one that helps for two steps.

| Version | On virtax | Wrong of the 16,875, as a whole |
|---|---|---|
| [30447bd](https://github.com/victorjayeoba/unrun/commit/30447bd) | All 240 tries right | 7,551 |
| [5089d5d](https://github.com/victorjayeoba/unrun/commit/5089d5d) | Stopped at the first miss | 11,421 |
| [cf7ef72](https://github.com/victorjayeoba/unrun/commit/cf7ef72) | All [400 searches](../README.md#200-searches-for-the-line) and [240 tries](../README.md#120-tries-with-three-fixes-each) right | 0, 0 in pieces, and 0 of 50,625 fixes |

To repeat this, put `unrun/guest.py` of that commit next to the programs of today. In 2,605 of the 7,551 the answer was the line that called the function instead of the one in it. The others were more wrong than that. So a perfect count says little when all of its programs are of a few shapes.

## What other people's programs showed

All programs so far were ours. So on 2 January 2027 we looked for trainings that had broken for somebody else, in [public questions](../README.md#20-programs-that-broke-for-other-people) on Stack Overflow, Data Science, Cross Validated and Artificial Intelligence. To keep us from picking those that suit unrun, a script did the choosing:

| Step | Left |
|---|---|
| Questions that our searches found, for words like "loss nan" or "gradient descent overflow" | 1,770 |
| The longest code in it is a whole program in Python 3 with a loop, with numpy or PyTorch and only common libraries, needs no file, and the question speaks of `nan`, overflow or something that grows | 69 |
| When it runs as posted in the Python 3.12 of today, its own numbers go over a million, to infinity or to `nan`, as its variables, its output and numpy's warnings show, and no other error stops it first | 20 |

Most of the 49 do not train anything, work as they were posted, or need a library as it was years ago, like scikit-learn with its Boston house prices. For each of the 20 we wrote down the variable that the question is about, and two conditions: over a million, and `nan` (or infinity, for the one that ends there). Seven of these 40 never come true. The other 33 were [in a commit](https://github.com/victorjayeoba/unrun/commit/2801295) before unrun saw any of the programs, and the first run on virtax is the one that counts.

All 33 answers were right. What else we saw:

- **The line is rarely the mistake.** For 12 of the 20 people say that the learning rate is too high or that the inputs are too large, and unrun names the line where the loss or the weights are computed. The nearest it came is the network with two hidden layers: it names the call of the sigmoid, which has a minus where a plus belongs, and the answer there suspects that function too.
- **An attribute shows its object.** Asked for `np.isnan(self.w_jk).any()`, unrun names the right line and then says `self: <ArtificialNeuralNetwork object at 0x7f…>` in place of the weights. So for this one answer we compared the line and not the values. It should show what the condition reads.
- **Half of them break inside a function.** After the search its variables are not names of the notebook, because the function has ended there as with the stop button. They are still in the traceback, and `%debug` and then `up` shows them. We had not written that down anywhere. Now [the guide](guide.md#back-to-the-line-that-broke-it) says it, and a test does it.
- **They are short.** The longest ran for 9.6 seconds. Nothing here says how unrun does in a training of hours.

## Why the room comes back late

Every point leaves a layer in the memory of its machine, and removing the point leaves the layer. virtax [merges layers](https://github.com/boxd-sh/virtax/blob/v0.1.25/worker/bin/src/work.rs#L9940) that no point needs, but only when a machine has more than eight. Our first test of the budget ran into that: four points filled a quarter of the memory, all four were removed, and the pool stayed as full as it was.

unrun now takes as many short-lived points as are missing to a merge, so that there are eight layers besides the one in use. In the same test the pool then went from 54% of the memory to 24%.

## How long a rewind into a cell takes

Four rewinds for each of three loops, by 2 seconds each. The restored kernel is still running the loop, so the first thing it gets is an interrupt. We first asked it whether it was awake, which cost time and let the loop run on.

| The loop | Whole rewind | With the question first | The loop ran on for | With the question first |
|---|---|---|---|---|
| sleeps 10 ms at a time | 406 to 563 ms | 677 to 1,092 ms | 105 to 123 ms | 198 to 260 ms |
| plain Python | 449 to 648 ms | 972 to 1,398 ms | 153 to 201 ms | 453 to 472 ms |
| numpy on 32 MB | 785 to 1,337 ms | 1,631 to 3,813 ms | one step at most | |

ipykernel can lose an interrupt that comes in the middle of a `print`, and the loop goes on. Without virtax, one sent as soon as a loop's output arrived was lost 12 of 303 times on a Mac and 19 of 62 times on a GitHub runner. The second one always worked. So unrun watches the output: a loop that still prints is told again after about a second, and a cell that has gone quiet after 5 seconds, because it may be saving something.

A second stop can also come while ipykernel replies to the first one. Without virtax, on a Mac, 91 of 1,103 cells that were stopped twice within 20 ms never got a reply, and Jupyter would show them as running for ever. In a machine that has just been started from a point the same moment lasts longer, because its memory is still being read, and there the reply was once cut off in the middle. ipykernel never sends the rest, and the next message comes glued to the half. That ended the proxy in [this run](https://github.com/victorjayeoba/unrun/actions/runs/52507979618). Now the proxy takes the second message out of the two, answers the stopped cell itself, and drops what is no message at all.
