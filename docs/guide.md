# How unrun behaves

What each command does in detail, and what to expect from a long session. The short version is in the [README](../README.md).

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

- A branch you are not on has no machine. It is its snapshots, and `%switch` starts a machine from the last one. [How long both take](../README.md#measurements) depends on how much is new: right after a cell that made 512 MiB of data they took 3.1 to 4.4 seconds in [this test run](https://github.com/victorjayeoba/unrun/actions/runs/52524578672), because they wait until all of it is stored.
- One branch runs at a time, and a command waits for the cells before it, so "Run all" works.
- Only the kernel changes. The cells and outputs in your notebook stay as they are.
- Restarting the kernel forgets the branches.

## Memory

- The room for snapshots is the server's memory and virtax's pool on its disk, whichever is fuller. virtax keeps a part of the pool free, 8 of 32 GiB on our test servers.
- Each branch keeps its last 20 snapshots. When all snapshots on the server hold more than half of the room, unrun gives up the older ones of the branch you are on and says so under the next cell. You keep your variables, and undo starts again from there. Other branches keep what they hold.
- After ten minutes in which nothing was asked of the kernel, its machine sleeps and its memory is free for others. The next cell wakes it. It stays awake while a widget, a thread or a process in it is computing. One that only waits, for a download say, does not count.
- A cell that writes files, even small ones, keeps about 100 MiB of the pool. Sleep, going back and changing branches give a part of it back, and restarting the kernel all of it.
- When there is no room left, cells go on without new snapshots, the ones you have stay, and unrun says so.
- A cell that changes or makes much data is slower than without unrun, because the first write to each piece of memory after a snapshot costs extra. The [table](../README.md#measurements) has the price. We measured it on virtual machines, where it is high, and not yet on a real server.
