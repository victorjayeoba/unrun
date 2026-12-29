"""Starts a kernel again and again, as the test that failed does."""
import os, signal, subprocess, sys, tempfile, time
from pathlib import Path
sys.path[:0] = ["tests/unit", "tests"]
import test_provisioner as t
from unrun import provisioner

os.environ["UNRUN_LOG"] = "DEBUG"
end, n, bad, slow = time.monotonic() + float(sys.argv[1]), 0, 0, 0
while time.monotonic() < end:
    n += 1
    with tempfile.TemporaryDirectory() as folder:
        log = open(Path(folder) / "log", "w+")
        manager, fake = t.jupyter(Path(folder))
        began = time.monotonic()
        manager.start_kernel(stderr=log)
        try:
            t.connect(manager)
        except RuntimeError as error:
            bad += 1
            print(n, error, "alive", manager.is_alive(), flush=True)
            print(Path(folder, "log").read_text()[-3000:], flush=True)
            print({p.name: p.read_text()[:300] for p in Path(folder, "machines").glob("*")}, flush=True)
            print(subprocess.run("ps -eo pid,ppid,stat,etime,args | grep -E 'ipykernel|fake_unrun' | cut -c1-200; ss -ltnp 2>/dev/null | cut -c1-140", shell=True, capture_output=True, text=True).stdout, flush=True)
            print(subprocess.run("for p in $(pgrep -f 'ipykernel|fake_unrun'); do echo == $p; sudo -n .venv/bin/py-spy dump --pid $p; done", shell=True, capture_output=True, text=True).stdout, flush=True)
        took = time.monotonic() - began
        slow = max(slow, took if took < 20 else 0)
        manager.shutdown_kernel(now=True)
        fake.close()
print(f"{bad} of {n} starts failed, the slowest good one took {slow:.1f} s", flush=True)
