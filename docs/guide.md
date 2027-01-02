# How unrun behaves

What each command does in detail, and what to expect from a long session. The short version is in the [README](../README.md).

## Inside a long cell

Your training loop has run for ten minutes and the loss has just turned into `nan`. `%unrun 30s` gives you the kernel as it was before that, in the middle of the loop, with the weights and the history of that moment. It works while the cell runs, after it has ended, and after it has killed the kernel.

- While a cell runs there is a snapshot every 10 seconds. You land on the newest one that is old enough, and the answer says how far back that was. When that would take back much more than you asked for, unrun says which command does it instead.
- The loop does not go on from there. It is stopped, and you have its variables.
- Only the time in which cells run counts. After a cell has ended, `%unrun 30s` means 30 seconds before its end, however long you looked at the result.
- For the last minute you have all of these snapshots, then one for each minute, and after 11 minutes one for every ten.
- They stay while you run other cells, so you can look at the loss first and go back then. They go when another long cell has its own, after 20 more cells, or when they take more than an eighth of the server's [room](#memory) as the next cell begins. unrun says so in the last case.
- While the cell still runs they may take a quarter of the room. Above that they are dropped, and from then on they come half as often. A cell that begins while more than half of the room is in use has none until there is room again.

What it cannot do:

- The restored loop runs on for a moment before it stops, usually one or two tenths of a second. ipykernel sometimes loses the interrupt, and then it takes one second for a loop that prints and five for a silent one. A step can be half done, as with the stop button, and code that quietly saves something when it is stopped has 5 seconds for it.
- The clock of the machine does not go back. Code that measures how long it has been running sees a jump.
- There is no snapshot while one long call into C code holds Python, because such a kernel could not be stopped either.

## Back to the line that broke it

`%unrun 30s` needs a guess. `%unrun loss > 10` does not. It finds the last time that the condition became true, and takes you to the moment before the line that did it:

```
looking for the line, in copies from 4 snapshots
back to before loss > 10, inside cell 1, 9 s earlier
line 9: loss = float(np.mean(wrong**2))
loss: 5.66, then 25.11
```

All variables are as they were before that line. You can look at the batch that did it, change the learning rate, and go on from there.

When the line is inside a function, its variables are not names of your notebook, so `loss` alone is a `NameError`. Run `%debug` as the next cell, type `up`, and then `p loss` shows the function's own, as they were before the line. The function itself has ended, so to go on from inside it use `%%try`, below.

It works by doing the same again. unrun starts copies of the machine from its snapshots, up to three at a time, and each copy judges the condition before every line that it runs. When one has found the line, another goes there and stops one line earlier. That one becomes your notebook. Until then your notebook stays as it is, so a search that finds nothing changes nothing.

- The condition is Python, with the names of your notebook: `loss != loss` finds `nan`, and so does `not loss < 10`. A name alone, like `%unrun broken`, is taken for a typing mistake. Write `broken is True`.
- Inside a function its own variables count, as in Python. Another `loss` does not, like an old one from an earlier cell, one that a helper has scaled, or the variable of a list comprehension. Lines of installed packages are not judged, and neither are other threads.
- When it became true several times, the last one counts. A loss that starts at 600, falls, and then breaks is found where it breaks.
- It takes about as long as the stretch that has to run again, and longer when the copies share the processors with your notebook. On a server with 4 CPUs, trainings of 42 to 78 seconds took 26 to 88 seconds to search. After 10 minutes it gives up. The stop button ends it at once. Python that runs many short lines goes many times slower while each of them is judged.
- A line is the smallest step. When a loop is written on one line, like `while True: a = f(a); b = g(a)`, unrun can only go back to before the loop.

What it cannot do:

- **The code has to do the same when it runs again.** Random numbers are the same, because the snapshot has their generator, unless the code makes a new one without a seed. What depends on the clock, on several threads or on the outside may differ. unrun compares the way both copies went through the code, and whether the condition is true at the end as it was before. When they differ it says so and changes nothing. It cannot notice every difference.
- **Two different things with one name can be mixed up.** An `evaluate()` that adds up a `loss` of its own may be named when that one gets high. And a condition like `self.loss > 10` is about every object that is called `self`.
- **The copies cannot reach the internet**, so that no email is sent twice. A download between the snapshot and the line fails when it runs again, and you come back to a kernel in which it has failed. Once a copy is your notebook, it reaches the internet again. Other notebooks' machines are on the same virtax network, and the copies do reach those: a cell that calls a server in one of them calls it again.

## Try fixes from there

You know the line now, and you have an idea what would have helped. Or three. `%%try` goes on from that moment with each of them, side by side:

```
%%try loss > 10
rate = rate / 2
rate = rate / 10
grow = 1
```

```
looking for the line, in copies from 6 snapshots
from just before it, inside cell 2
line 21: loss, step, rate = np.mean(wrong**2), step + 1, rate * grow
loss: 6.592, then 15.07
try-1   rate = rate / 2    loss: 15.46     loss > 10 again, line 21, 27 s
try-2   rate = rate / 10   loss: 0.03958   ended, 35 s
try-3   grow = 1           loss: nan       still loss > 10 at the end, 35 s
%switch try-2 goes on from there. Your notebook is as it was
```

The table fills while they run. Half the rate looked like the cure for 27 seconds, and letting the rate grow no further came too late. [The same with PyTorch](../README.md#with-pytorch) is in the README.

Each line is a fix, up to 8 of them. What shares a line goes together: `clip = 1; rate = rate / 10`. All of them start from the same memory, with the same batch and the same random numbers, so they differ by nothing but the fix. Your notebook stays as it is, and a cell that still runs goes on running.

- **The line that broke it still runs.** A loss only says what the step before it has done, so no fix is in time for that one. A fix holds when the condition becomes false after that and is still false when the cell ends.
- `ended` is a fix that held. `loss > 10 again` is one that helped for a while, and says where that was over. `still loss > 10 at the end` never helped. A loss that becomes `nan` counts as broken, although `nan > 10` is false in Python. Gaps that were in the data before do not. A fix or a cell that fails shows its error.
- Each fix that held is a branch now, as it was at the end of the cell. `%switch try-2` makes it your notebook. The next `%%try` forgets those you have not switched to.
- A fix runs just before the line and sees what the line sees. Inside a function it changes the function's own variables, or those of the function that called it. A fix may use names of its own on the way, as in `for group in optimizer.param_groups: group['lr'] /= 10`. A new name that it only sets is an error, so that a typing mistake is not taken for a fix that did nothing.
- The stop button ends all of them where they are, and keeps those that hold so far. That is the way to try fixes on a loop that has no end. After 10 minutes unrun does the same by itself. A fix that is in the middle of a long call into C code by then is given up after 10 seconds.
- It needs what the search needs: code that does the same when it runs again, and no download. Each fix is a machine of its own, so eight of them on a server with 4 CPUs take their time.

## Branches

You have loaded the data and trained for a while, and there are two ways to go on. `%branch fast` starts a second line from this moment, `%switch main` brings back the first one as you left it, and undo works on each of them.

```
* main: start, cell 1, cell 2
  fast, from cell 1 of main: cell 2
```

- A branch you are not on has no machine. It is its snapshots, and `%switch` starts a machine from the last one. [How long both take](../README.md#measurements) depends on how much is new: right after a cell that made 512 MiB of data they took 3.1 to 4.4 seconds in [this test run](https://github.com/victorjayeoba/unrun/actions/runs/52524578672), because they wait until all of it is stored.
- One branch runs at a time. `%branch` and `%switch` wait for the cells before them, so "Run all" works. `%unrun`, `%%try` and `%tree` are also for a cell that still runs, so they do not wait.
- Only the kernel changes. The cells and outputs in your notebook stay as they are.
- Restarting the kernel forgets the branches, and deletes the machine with all files in it.

## Between cells

`%unrun` goes back to the moment before the cell, not only to the end of the one before it. What a thread, an `asyncio` task, a child process or a widget changed after a cell had ended is kept. A program that was started with `!cmd &` and has left the kernel is not seen, and what it did since the last cell can be lost.

## Memory

- The room for snapshots is the server's memory and virtax's pool on its disk, whichever is fuller. virtax keeps a part of the pool free, 8 of 32 GiB on our test servers. Only the second half of the pool counts, because it books 64 MiB or more for each snapshot, however small: a pool that is three quarters full is half of the room.
- unrun cannot tell its snapshots from other data in that room, so what others keep there counts too.
- Each branch keeps the snapshots after its last 20 cells. When more than half of the room is in use and this kernel's part has grown, unrun gives up the older ones of the branch you are on and says so under the next cell. Right after a cell that has snapshots inside it waits for one more cell, up to five eighths of the room, so that you can look at the result and then go back into it. You keep your variables, and undo starts again from there. Other branches keep what they hold.
- After ten minutes in which nothing was asked of the kernel, its machine sleeps and its memory is free for others. The next cell wakes it. It stays awake while a widget, a thread or a process in it is computing. One that only waits, for a download say, does not count.
- A cell that writes files, even small ones, keeps about 100 MiB of the pool. Sleep, going back and changing branches give a part of it back, and restarting the kernel all of it, together with the files.
- When there is no room left, cells go on without new snapshots, the ones you have stay, and unrun says so.
- A cell that changes or makes much data is slower than without unrun, because the first write to each piece of memory after a snapshot costs extra. The [table](../README.md#measurements) has the price. We measured it on virtual machines, where it is high, and not yet on a real server.
