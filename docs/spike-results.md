# What virtax points can do for a live Python kernel

Measured with virtax 0.1.25 to decide what to build: s1 to s10 on 28 December 2026, before any of unrun was written, the rest on 29 December.

**Host:** free GitHub-hosted `ubuntu-26.04` runners, 4 vCPU and 15 GiB of memory, kernel 7.0, virtax installed on one node. The runners are virtual machines themselves, so every number is nested. Each test had a fresh runner, some AMD EPYC and some Intel Xeon, so compare numbers inside a table and not between tables. Every test ran once unless a row says otherwise.

The runs: [s1 to s7](https://github.com/victorjayeoba/unrun/actions/runs/52339373904), and later ones for [s2](https://github.com/victorjayeoba/unrun/actions/runs/52341208868), [s4 and s5b](https://github.com/victorjayeoba/unrun/actions/runs/52341503310), [s5a](https://github.com/victorjayeoba/unrun/actions/runs/52340567585), [s8](https://github.com/victorjayeoba/unrun/actions/runs/52340833180), [s9](https://github.com/victorjayeoba/unrun/actions/runs/52342037447), [s10](https://github.com/victorjayeoba/unrun/actions/runs/52342372783), [s11](https://github.com/victorjayeoba/unrun/actions/runs/52476698880), [s12](https://github.com/victorjayeoba/unrun/actions/runs/52477527112), and [s13 and s14](https://github.com/victorjayeoba/unrun/actions/runs/52500828448).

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
| A point after each cell, all kept | 89 | The pool was full: 32 GiB, of which virtax keeps 8 free. About 270 MiB a point for cells that change one variable |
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
