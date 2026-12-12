import asyncio


class Probe:
    """Records what handlers did, so tests can observe it."""

    def __init__(self):
        self.events = []
        self._gates = {}

    def gate(self, name):
        if name not in self._gates:
            self._gates[name] = asyncio.Event()
        return self._gates[name]

    async def open_gate(self, name):
        self.gate(name).set()


def register(container, config):
    container.register("probe", Probe())
