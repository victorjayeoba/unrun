"""Makes one video of the frames of a take, each shown for as long as it was."""

import json
import subprocess
from itertools import pairwise
from pathlib import Path

OUT = Path("results/film")

frames = json.loads((OUT / "take.json").read_text())["frames"]
lines = []
for (name, at), (_, until) in pairwise(frames):
    lines += [f"file {name}", f"duration {max(until - at, 0.001):.4f}"]
(OUT / "frames.txt").write_text("\n".join(lines))
subprocess.run(
    [
        "ffmpeg",
        "-v",
        "error",
        "-y",
        "-f",
        "concat",
        "-i",
        "frames.txt",
        "-vf",
        "fps=30,crop=trunc(iw/2)*2:trunc(ih/2)*2,format=yuv420p",
        "-c:v",
        "libx264",
        "-preset",
        "medium",
        "-crf",
        "12",
        "take.mp4",
    ],
    cwd=OUT,
    check=True,
)
