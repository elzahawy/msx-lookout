"""Available data sources. To add one: implement Provider and list it in build_providers."""

from __future__ import annotations

from ...config import Settings
from .base import BidAsk, Provider, ProviderError
from .binance import BinanceProvider
from .ecb import EcbProvider
from .msx import MsxProvider
from .simulated import SimulatedProvider
from .twelvedata import TwelveDataProvider

__all__ = ["BidAsk", "Provider", "ProviderError", "build_providers"]


def build_providers(settings: Settings) -> dict[str, Provider]:
    sources: list[Provider] = [
        BinanceProvider(),
        EcbProvider(),
        TwelveDataProvider(settings.twelvedata_api_key),
        MsxProvider(settings.msx_unofficial_api),
        SimulatedProvider(settings.enable_simulated_data),
    ]
    return {p.name: p for p in sources}
