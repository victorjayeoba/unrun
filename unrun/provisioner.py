import asyncio
from functools import cache

from jupyter_client.provisioning import LocalProvisioner

from unrun.vm import VirtaxMachines, VmError


@cache
def _machines() -> VirtaxMachines:
    return VirtaxMachines()


class UnrunProvisioner(LocalProvisioner):
    """To Jupyter, the proxy is the kernel: a local process that it starts, watches and
    stops. The proxy makes the machine, and this removes all of it afterwards."""

    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        # Restarts can overlap: Jupyter's own of a kernel that died, and the user's.
        self._changing = asyncio.Lock()

    @property
    def _name(self) -> str:
        return f"unrun-{self.kernel_id}"

    async def launch_kernel(self, cmd, **kwargs):
        async with self._changing:
            if await self.poll() is None:
                return self.connection_info
            # What goes wrong here is shown in the notebook, so ask virtax for something.
            # In a thread, because Jupyter serves its other notebooks on this one.
            await asyncio.to_thread(lambda: _machines().base())
            return await super().launch_kernel([*cmd, self._name], **kwargs)

    async def cleanup(self, restart=False):
        async with self._changing:
            if await self.poll() is None:
                await self.kill()
                await self.wait()
            try:
                await asyncio.to_thread(lambda: _machines().remove_kernel(self._name))
            except VmError as error:
                self.log.warning("could not remove all of %s: %s", self._name, error)
        await super().cleanup(restart)
