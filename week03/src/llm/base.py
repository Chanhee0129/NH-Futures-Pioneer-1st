from abc import ABC, abstractmethod


class Provider(ABC):
    name = "abstract"
    model = "unspecified"

    @abstractmethod
    def complete(self, context, schema):
        """Return {content: JSON text, model: actual model, usage: token counts}."""


class DisabledProvider(Provider):
    name, model = "disabled", "none"

    def complete(self, context, schema):
        raise RuntimeError("llm_disabled")
