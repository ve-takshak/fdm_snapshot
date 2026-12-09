"""Provider registry: add a new provider class here and a seed entry in db.PROVIDER_SEEDS."""
from .tesco import TescoProvider

PROVIDERS = {
    "tesco": TescoProvider,
}


def get_provider(key):
    cls = PROVIDERS.get(key)
    if cls is None:
        raise KeyError(f"No provider implementation for '{key}'")
    return cls()
