"""Shared market module model types."""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Dict, List


@dataclass(frozen=True)
class DataRequirement:
    """Configuration needed or recommended for a market data capability."""

    key: str
    label: str
    setting_keys: List[str] = field(default_factory=list)
    required: bool = False
    recommended: bool = False
    purpose: str = "market data"
    built_in: bool = False


@dataclass(frozen=True)
class MarketModule:
    """Canonical market capability declaration.

    ``asset_class`` / ``product_type`` / ``api_family`` are the market's declared
    product taxonomy (debt ledger R117): the search faces and the catalogue writer
    derive from these fields instead of the historical ``crypto`` / ``spot``
    literals.  They stay empty for every market that predates CNETF, whose
    behaviour is pinned byte-for-byte by ``registry.LEGACY_ASSET_CLASS_MARKETS``
    (``product_type='crypto'``, ``api_family='spot'`` is the seed default of the
    whole catalogue, not a CNETF-specific defect).
    """

    key: str
    label: str
    description: str
    asset_class: str
    symbol_hint: str
    base_currency: str = ""
    features: List[str] = field(default_factory=list)
    data_requirements: List[DataRequirement] = field(default_factory=list)
    live_brokers: List[str] = field(default_factory=list)
    supports: Dict[str, Any] = field(default_factory=dict)
    # Declared taxonomy for markets whose catalogue rows must not inherit the
    # legacy crypto/spot defaults.  Empty = inherit the legacy answer verbatim.
    product_type: str = ""
    api_family: str = ""

