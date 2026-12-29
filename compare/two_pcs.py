"""One runner over two PCs' Ollama: the model that writes here, its helpers on the other PC."""

from worker_node.runner import OllamaRunner


class TwoPcs:
    """Only for the comparison. Each PC keeps its own model loaded; only a PC that has to run two
    different ones unloads the first."""

    def __init__(self, here: OllamaRunner, there: OllamaRunner, helpers: set[str]):
        self.here, self.there, self._helpers = here, there, helpers
        self._last: dict[OllamaRunner, str] = {}
        self._now = here

    def _of(self, model: str) -> OllamaRunner:
        return self.there if model in self._helpers else self.here

    @property
    def streamed(self) -> int:
        return self._now.streamed

    async def list_models(self) -> list[str]:
        """Each PC counts only for the models it is asked for."""
        there = [m for m in await self.there.list_models() if m.removesuffix(":latest") in self._helpers or m in self._helpers]
        return [m for m in await self.here.list_models() if m not in self._helpers] + there

    async def memory(self, model: str):
        return await self._of(model).memory(model)

    async def abilities(self, model: str):
        return await self._of(model).abilities(model)

    async def unload(self, model: str) -> None:
        """Nothing: the crew asks for this at every change of model, but the other PC's model is in nobody's way."""

    async def generate(self, prompt: str, model: str, check, **options) -> str:
        self._now = pc = self._of(model)
        before = self._last.get(pc)
        if before and before != model:
            await pc.unload(before)
        self._last[pc] = model
        return await pc.generate(prompt, model, check, **options)

    async def aclose(self) -> None:
        await self.here.aclose()
        await self.there.aclose()
