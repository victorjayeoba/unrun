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
    P->>A: start from a snapshot, without internet
    P->>A: judge "loss > 10" before every line
    A-->>P: held at the first line
    P->>P: snapshot of the held copy
    P->>A: go
    A-->>P: became true after 2,184 lines, and its trail
    P->>B: start from that snapshot
    P->>B: go 2,183 lines
    B-->>P: stands there, with the same trail
    P->>B: internet back, you are the notebook now
```

**Why count lines?** Time is different in every copy, and the number of lines is not. A copy that is held stands still inside Python, so every machine that starts from it goes the same way.

**Why two copies?** The first only knows that it has passed the line when it is past it, and a program cannot be run backwards. The second goes only as far as to where that line begins.

**Why a trail?** Each copy folds the numbers of its lines into one checksum. When the two differ, the program did something else the second time, for example because it read the clock. Then unrun says that it cannot tell. A wrong line would be worse than none.

**Why the last time and not the first?** A loss often starts high, falls, and breaks later. So each copy runs to the end of its stretch, and the newest stretch is searched first. Two older ones run beside it, for the case that nothing is found there.

**How does a copy know that its stretch is over?** Not by the clock, because copies share the processors with the notebook and are slower. unrun writes down the place where the next stretch began: the function, the line, and there every whole number and the length of every list. The copy is at the end when it comes by that place. This was the hardest part to get right. [Counting 200 searches](spike-results.md#what-the-count-of-200-searches-found) found three kinds of place that were missed at first: inside compiled code, just after a line was done, and on the way into a function.

**Whose `loss`?** This was the other hard part. A notebook is full of things with that name: a global one that an earlier cell left behind, the argument of a helper that scales it, the variable of a list comprehension, and one more for each call of a recursive function. A line has done it only if the same variable was fine before. So each value belongs to a function and to one call of it, or to all the functions that share the variable, and unrun keeps what the condition was for each. When it becomes true for one of them, that counts once, because the others often get the same loss next, as an argument or as what a function returns. Lines are judged only in the function that has the names of the condition, and only once they have a value there.

**What if a copy cannot know that?** One that begins between two calls of a training function has not seen how high the loss was in the call before. It says so, and gives its answer for both cases. The search then takes the one that fits what a copy from an earlier snapshot has seen. When there is no older one, unrun says that the condition may have been true before. [A count of 200 searches](spike-results.md#what-no-count-had-found) found that this was missing.

**Why no internet?** Code that runs again would send its emails again. The copy that becomes the notebook gets it back while it runs. What is on the same virtax network can still be reached, which is how virtax's egress rule works. All notebooks of a cluster share one, so a cell that calls a server in another notebook calls it again.

## Several fixes from one moment

`%%try loss > 10` needs the same two copies. The second one is not stopped before the line but held there, in the middle of the running cell, and captured once more. Every fix gets a machine from that point. In each of them the same Python stands at the same line with the same memory. unrun runs the fix in the function that is held there, lets the program go, and watches the condition until the cell ends.

**Why does the line itself not count?** Our first version threw a fix out as soon as the condition was true again. On virtax it threw out every fix for a real training, after 0 seconds: the loss is measured at that line, from weights that the step before has already spoiled. So the program goes on as if the condition were true already, and a fix holds when it becomes false and stays so.

**Why is `nan` broken?** Because `nan > 10` is false. Without this rule the fix that does nothing would win: its loss grows until it is no number any more. What was `nan` before the fix does not count, as in data that has gaps.

**How does a fix change a variable of a function that is running?** Up to Python 3.12, which the kernel has, `frame.f_locals` is a copy for functions. CPython writes that copy back when it is asked to with `PyFrame_LocalsToFast`, and since 3.13 writing to `f_locals` is enough. Each name is looked up as the function sees it: first its own, then those of the functions that called it.

**Why are the fixes branches and not notebooks?** One of them is usually right, and the others should cost nothing once that is known. A branch is a point and has no machine.

## Decisions

| Decision                                             | Why                                                                                                               |
| ---------------------------------------------------- | ----------------------------------------------------------------------------------------------------------------- |
| Use virtax as it is, without a patch                 | It needs nothing but virtax 0.1.30. What stood in the way we [reported](../README.md#known-limits)          |
| Swap whole machines instead of saving variables      | A thread, an open file and a half-used generator cannot be saved from Python                                      |
| Judge the condition with `sys.monitoring`            | It is part of Python since 3.12 and costs nothing until a search begins. Nothing watches the user's own run       |
| Judge only the user's lines                          | Lines of installed packages are many, and nobody would change them                                                |
| Three copies at a time for a search                  | Each takes a processor from the others and from the notebook. A server has 4 in our tests                         |
| All fixes at once                                    | They can be compared while they run, and a loop without an end would never make room for the next one             |
| Snapshots inside a cell stay when the next cell runs | Everybody looks at the loss first and goes back then                                                              |
| No redo                                              | It would have to keep what every undo leaves behind. A branch does that when it is wanted                         |
| Give up old snapshots instead of failing             | A kernel that stands still for want of room is worse than one that cannot go back as far. unrun says what is gone |

## Others who go back

- **[Kishu](https://github.com/illinoisdata/kishu)** saves the variables of a notebook after each cell. It needs no server and works in any Jupyter. The README [compares both](../README.md#what-comes-back).
- **[rr](https://rr-project.org)** records a Linux program and runs it backwards in a debugger. The program has to be started under it.
- **[whodunit](https://github.com/itssaharsh/whodunit)**, from this hackathon, asks the same kind of question of a C or C++ server on virtax. It records every network packet, so it can also name the request that did it. unrun records nothing, works on a notebook, and leaves you in the live kernel before the line, to change something and go on.
- **[Rhod](https://github.com/Mahrez-cmd/rhod)**, also from this hackathon, finds the request that broke a running machine, and tries fixes on copies from before that request.
- **[Pelquin](https://github.com/subheeksh5599/pelquin)**, from this hackathon too, is a debugger for live Python servers. You set a breakpoint, a copy of the server stops there, and it can try three fixes from that line. unrun needs no breakpoint: it finds the line after everything has gone wrong, and says which fix lasts until the end of the program.
