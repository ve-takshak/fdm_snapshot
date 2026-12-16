"""Provider registry: add a new provider class here and a seed entry in db.PROVIDER_SEEDS."""
from .apple import AppleProvider
from .arlo import ArloProvider
from .ee import EEProvider
from .simplisafe import SimpliSafeProvider
from .sky import SkyProvider
from .tapo import TapoProvider
from .tesco import TescoProvider
from .vodafone import VodafoneProvider

PROVIDERS = {
    "tesco": TescoProvider,
    "ee": EEProvider,
    "vodafone": VodafoneProvider,
    "tapo": TapoProvider,
    "simplisafe": SimpliSafeProvider,
    "sky": SkyProvider,
    "arlo": ArloProvider,
    "apple": AppleProvider,
}


def get_provider(key):
    cls = PROVIDERS.get(key)
    if cls is None:
        raise KeyError(f"No provider implementation for '{key}'")
    return cls()
