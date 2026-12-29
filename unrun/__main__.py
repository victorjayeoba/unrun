import asyncio
import json
import logging
import os
import sys
from pathlib import Path

from unrun.proxy import Proxy
from unrun.tree import Tree
from unrun.vm import PORTS, Machines, VirtaxMachines

log = logging.getLogger("unrun")


def main(machines: Machines) -> None:
    """The process that Jupyter starts as the kernel."""
    logging.basicConfig()
    file, machine, name = sys.argv[1:]
    info = json.loads(Path(file).read_text())
    listen = {c: f"tcp://{info['ip']}:{info[f'{c}_port']}" for c in PORTS}
    proxy = Proxy(machines, Tree(), info["key"].encode(), listen, machine, name)
    status = 1
    try:
        if not asyncio.new_event_loop().run_until_complete(_serve(proxy)):
            machines.remove_kernel(name)
        status = 0
    except Exception:
        log.exception("the proxy stopped")
    finally:
        # Not sys.exit, which waits for calls to virtax: up to 5 minutes for a point.
        os._exit(status)


async def _serve(proxy: Proxy) -> bool:
    """False if Jupyter died, and so cannot remove the machine."""
    jupyter = int(os.environ["JPY_PARENT_PID"])
    serving = asyncio.create_task(proxy.run())
    while not serving.done():
        if os.getppid() != jupyter:
            return False
        await asyncio.wait([serving], timeout=1)
    serving.result()
    return True


if __name__ == "__main__":
    main(VirtaxMachines())
