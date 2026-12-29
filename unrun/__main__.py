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
    logging.basicConfig(format="%(asctime)s %(name)s %(levelname)s: %(message)s")
    log.setLevel(os.environ.get("UNRUN_LOG", "WARNING"))
    file, name = sys.argv[1:]
    info = json.loads(Path(file).read_text())
    listen = {c: f"tcp://{info['ip']}:{info[f'{c}_port']}" for c in PORTS}
    proxy = Proxy(machines, Tree(), info["key"].encode(), listen, name)
    status = 1
    try:
        asyncio.new_event_loop().run_until_complete(_serve(proxy))
        status = 0
    except Exception:
        log.exception("the proxy stopped")
    try:
        # Jupyter does too, unless it is gone or has given up on this kernel.
        machines.remove_kernel(name)
    except Exception:
        log.exception("could not remove all of %s", name)
    finally:
        # Not sys.exit, which waits for calls to virtax: up to 5 minutes for a point.
        os._exit(status)


async def _serve(proxy: Proxy) -> None:
    """Until Jupyter stops the proxy, or dies."""
    jupyter = int(os.environ["JPY_PARENT_PID"])
    serving = asyncio.create_task(proxy.run())
    while not serving.done():
        if os.getppid() != jupyter:
            serving.cancel()
        await asyncio.wait([serving], timeout=1)
    if not serving.cancelled():
        serving.result()


if __name__ == "__main__":
    main(VirtaxMachines())
