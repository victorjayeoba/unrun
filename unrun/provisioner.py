import asyncio
from functools import cache

from jupyter_client.provisioning import LocalProvisioner

from unrun.vm import VirtaxMachines, VmError


@cache
def _machines() -> VirtaxMachines:
    return VirtaxMachines()


class UnrunProvisioner(LocalProvisioner):
    """To Jupyter, the proxy is the kernel: a local process that it starts, watches and
    stops. This adds the machine, there before the proxy starts and gone after it."""

    @property
    def _name(self) -> str:
        return f"unrun-{self.kernel_id}"

    async def launch_kernel(self, cmd, **kwargs):
        key = self.connection_info["key"].decode()
        try:
            # In a thread, because Jupyter serves its other notebooks on this one.
            machine = await asyncio.to_thread(
                lambda: _machines().create_kernel(self._name, key)
            )
            return await super().launch_kernel([*cmd, machine, self._name], **kwargs)
        except Exception:
            await self._remove_kernel()
            raise

    async def cleanup(self, restart=False):
        await self._remove_kernel()
        await super().cleanup(restart)

    async def _remove_kernel(self) -> None:
        try:
            await asyncio.to_thread(lambda: _machines().remove_kernel(self._name))
        except VmError as error:
            self.log.warning("could not remove all of %s: %s", self._name, error)
