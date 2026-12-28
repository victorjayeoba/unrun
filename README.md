# unrun

Undo for Jupyter notebooks. The kernel runs in a [virtax](https://github.com/boxd-sh/virtax) machine, every finished cell is a snapshot with memory, and `%unrun` goes back to before it ran.

Work in progress for the virtax holiday hackathon, started on 28 December 2026. Nothing here is ready to use yet.

So far, `spikes/` measures what virtax points can and cannot do for a live Python kernel, on a free GitHub runner. The results are in [docs/spike-results.md](docs/spike-results.md).
