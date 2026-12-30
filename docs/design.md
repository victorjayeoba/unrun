# How unrun works inside

For readers of the code. What it does for a user is in the [README](../README.md), and every experiment named here (s4, s8 and so on) is in [spike-results.md](spike-results.md).

## A proxy that Jupyter takes for the kernel

A kernel cannot be replaced behind Jupyter's back, because Jupyter holds five open connections to it. So Jupyter gets connections to a proxy, and the proxy has its own to the kernel. When the machine behind it changes, only the second set is made anew.

The proxy runs one cell at a time. It keeps the cells that wait in its own queue and not in the kernel's, because a kernel that goes back in time would take its queue with it.

What holds for every change of the machine:

- **The new kernel answers before the old one is let go.** When it does not, the notebook stays where it was, and the user reads why.
- **What is being made can be found.** A machine or a snapshot whose maker was stopped halfway is still waited for and removed. Everything carries one label, and each live test ends by checking that nothing is left.
- **A snapshot that fails does not disturb the cell.** It is left out, and unrun says so.

## When is a snapshot a snapshot?

`machine.capture` returns before the machine has been captured, so the next cell must wait. virtax has no event for the right moment. The disk that belongs to the snapshot turns ready just as the machine goes on, and unrun waits for that (s4, s8). This is seen and not promised, which is why a test on real virtax checks it at every push.

## Into the middle of a cell

A snapshot inside a cell holds a kernel that is busy. When a machine starts from it, the loop goes on at once. The proxy sends an interrupt first and asks its first question after that. ipykernel can lose an interrupt that comes in the middle of a `print`, so the proxy listens on all channels and repeats it.

A snapshot can also be from the last moment of a kernel that then died. It dies again, and unrun takes the one before.

## The line that broke it

`%unrun loss > 10` has to find a line in a program that has already run and that nobody watched. Copies of the machine run it again.

```mermaid
sequenceDiagram
    participant P as unrun proxy
    participant A as first copy
    participant B as second copy
    P->>A: start from a snapshot, without network
    P->>A: judge "loss > 10" before every line
    A-->>P: held at the first line
    P->>P: snapshot of the held copy
    P->>A: go
    A-->>P: became true after 2,184 lines, and its trail
    P->>B: start from that snapshot
    P->>B: go 2,183 lines
    B-->>P: stands there, with the same trail
    P->>B: network back, you are the notebook now
```

**Why count lines?** Time is different in every copy, and the number of lines is not. A copy that is held stands still inside Python, so every machine that starts from it goes the same way.

**Why two copies?** The first only knows that it has passed the line when it is past it, and a program cannot be run backwards. The second goes one line less far.

**Why a trail?** Each copy folds the numbers of its lines into one checksum. When the two differ, the program did something else the second time, for example because it read the clock. Then unrun says that it cannot tell. A wrong line would be worse than none.

**Why the last time and not the first?** A loss often starts high, falls, and breaks later. So each copy runs to the end of its stretch, and the newest stretch is searched first. Two older ones run beside it, for the case that nothing is found there.

**How does a copy know that its stretch is over?** Not by the clock, because copies share the processors with the notebook and are slower. unrun writes down the place where the next stretch began: the function, the line, and every number or length that counts up there. The copy is at the end when it comes by that place. This was the hardest part to get right. [Counting 200 searches](spike-results.md#what-the-count-of-200-searches-found) found three kinds of place that were missed at first: inside compiled code, just after a line was done, and on the way into a function.

**Why no network?** Code that runs again would send its emails again. The copy that becomes the notebook gets its network back while it runs.

## Decisions

| Decision                                             | Why                                                                                                               |
| ---------------------------------------------------- | ----------------------------------------------------------------------------------------------------------------- |
| Use virtax as it is, without a patch                 | It works on any cluster of virtax 0.1.27. What stood in the way we [reported](../README.md#known-limits)          |
| Swap whole machines instead of saving variables      | A thread, an open file and a half-used generator cannot be saved from Python                                      |
| Judge the condition with `sys.monitoring`            | It is part of Python since 3.12 and costs nothing until a search begins. Nothing watches the user's own run       |
| Judge only the user's lines                          | Lines of installed packages are many, and nobody would change them                                                |
| Three copies at a time                               | Each takes a processor from the others and from the notebook. A server has 4 in our tests                         |
| Snapshots inside a cell stay when the next cell runs | Everybody looks at the loss first and goes back then                                                              |
| No redo                                              | It would have to keep what every undo leaves behind. A branch does that when it is wanted                         |
| Give up old snapshots instead of failing             | A kernel that stands still for want of room is worse than one that cannot go back as far. unrun says what is gone |

## Others who go back

- **[Kishu](https://github.com/illinoisdata/kishu)** saves the variables of a notebook after each cell. It needs no server and works in any Jupyter. The README [compares both](../README.md#what-comes-back).
- **[rr](https://rr-project.org)** records a Linux program and runs it backwards in a debugger. The program has to be started under it.
- **[whodunit](https://github.com/itssaharsh/whodunit)**, from this hackathon, asks the same kind of question of a C or C++ server on virtax. It records every network packet, so it can also name the request that did it. unrun records nothing, works on a notebook, and leaves you in the live kernel before the line, to change something and go on.
- **[Rhod](https://github.com/Mahrez-cmd/rhod)**, also from this hackathon, finds the request that broke a running machine.
