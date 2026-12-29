# How unrun behaves

What each command does in detail, and what to expect from a long session. The short version is in the [README](../README.md).

## Inside a long cell

Your training loop has run for ten minutes and the loss has just turned into `nan`. `%unrun 30s` gives you the kernel as it was before that, in the middle of the loop, with the weights and the history of that moment. It works while the cell runs, after it has ended, and after it has killed the kernel.

- While a cell runs there is a snapshot every 10 seconds. You land on the newest one that is old enough, and the answer says how far back that was. When that would take back much more than you asked for, unrun says which command does it instead.
- The loop does not go on from there. It is stopped, and you have its variables.
- Time between cells does not count. After a cell has ended, `%unrun 30s` means 30 seconds before its end.
- For the last minute you have all of these snapshots, then one for each minute, and after 11 minutes one for every ten.
- They stay until you run the next cell. Once they take more than a quarter of the server's [room](#memory) they are dropped, and from then on they come half as often. A cell that begins while more than half of the room is in use has none until there is room again.

What it cannot do:

- The restored loop runs on for a moment before it stops, one or two tenths of a second in our tests. ipykernel sometimes loses the interrupt, and then it takes one second for a loop that prints and five for a silent one. A step can be half done, as with the stop button, and code that quietly saves something when it is stopped has 5 seconds for it.
- The clock of the machine does not go back. Code that measures how long it has been running sees a jump.
- There is no snapshot while one long call into C code holds Python, because such a kernel could not be stopped either.

## Branches

You have loaded the data and trained for a while, and there are two ways to go on. `%branch fast` starts a second line from this moment, `%switch main` brings back the first one as you left it, and undo works on each of them.

```
* main: start, cell 1, cell 2
  fast, from cell 1 of main: cell 2
```

- A branch you are not on has no machine. It is its snapshots, and `%switch` starts a machine from the last one. [How long both take](../README.md#measurements) depends on how much is new: right after a cell that made 512 MiB of data they took 3.1 to 4.4 seconds in [this test run](https://github.com/victorjayeoba/unrun/actions/runs/52524578672), because they wait until all of it is stored.
- One branch runs at a time, and a command waits for the cells before it, so "Run all" works.
- Only the kernel changes. The cells and outputs in your notebook stay as they are.
- Restarting the kernel forgets the branches, and deletes the machine with all files in it.

## Memory

- The room for snapshots is the server's memory and virtax's pool on its disk, whichever is fuller. virtax keeps a part of the pool free, 8 of 32 GiB on our test servers. Only the second half of the pool counts, because it books 64 MiB or more for each snapshot, however small: a pool that is three quarters full is half of the room.
- unrun cannot tell its snapshots from other data in that room, so what others keep there counts too.
- Each branch keeps the snapshots after its last 20 cells. When more than half of the room is in use and this kernel's part has grown, unrun gives up the older ones of the branch you are on and says so under the next cell. You keep your variables, and undo starts again from there. Other branches keep what they hold.
- After ten minutes in which nothing was asked of the kernel, its machine sleeps and its memory is free for others. The next cell wakes it. It stays awake while a widget, a thread or a process in it is computing. One that only waits, for a download say, does not count.
- A cell that writes files, even small ones, keeps about 100 MiB of the pool. Sleep, going back and changing branches give a part of it back, and restarting the kernel all of it, together with the files.
- When there is no room left, cells go on without new snapshots, the ones you have stay, and unrun says so.
- A cell that changes or makes much data is slower than without unrun, because the first write to each piece of memory after a snapshot costs extra. The [table](../README.md#measurements) has the price. We measured it on virtual machines, where it is high, and not yet on a real server.
