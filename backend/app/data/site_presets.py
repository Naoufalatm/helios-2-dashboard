from __future__ import annotations

from app.schemas.source_pages import SitePreset


SITE_PRESETS = [
    SitePreset(
        id="buttenwiesen",
        label="Buttenwiesen",
        latitude=48.60,
        longitude=10.72,
        summary="Validated in the SARAH-3 workflow as the first complete site-extraction preset.",
    ),
    SitePreset(
        id="minden",
        label="Minden",
        latitude=52.289,
        longitude=8.914,
        summary="Germany project context preset around the HSBI Minden location.",
    ),
    SitePreset(
        id="freiburg",
        label="Freiburg",
        latitude=47.999,
        longitude=7.842,
        summary="Additional southern Germany comparison preset for broader radiation context.",
    ),
    SitePreset(
        id="augsburg",
        label="Augsburg",
        latitude=48.370,
        longitude=10.898,
        summary="Near-Buttenwiesen Bavaria comparison preset for regional radiation checks.",
    ),
    SitePreset(
        id="munich",
        label="Munich",
        latitude=48.137,
        longitude=11.575,
        summary="Southern Germany metro preset for alpine-foreland radiation context.",
    ),
    SitePreset(
        id="stuttgart",
        label="Stuttgart",
        latitude=48.775,
        longitude=9.182,
        summary="Southwest Germany industrial-region preset for cloud-impact comparison.",
    ),
    SitePreset(
        id="frankfurt",
        label="Frankfurt",
        latitude=50.110,
        longitude=8.682,
        summary="Central Germany preset useful for west-to-east cloud progression checks.",
    ),
    SitePreset(
        id="cologne",
        label="Cologne",
        latitude=50.938,
        longitude=6.960,
        summary="Western Germany preset for Rhine corridor radiation context.",
    ),
    SitePreset(
        id="berlin",
        label="Berlin",
        latitude=52.520,
        longitude=13.405,
        summary="Eastern Germany capital-region preset for north-east cloud and radiation comparison.",
    ),
    SitePreset(
        id="leipzig",
        label="Leipzig",
        latitude=51.339,
        longitude=12.373,
        summary="Central-east Germany preset for interior land-surface radiation context.",
    ),
    SitePreset(
        id="dresden",
        label="Dresden",
        latitude=51.050,
        longitude=13.737,
        summary="Saxony preset useful for eastern Germany cloud-impact studies.",
    ),
    SitePreset(
        id="hannover",
        label="Hannover",
        latitude=52.375,
        longitude=9.732,
        summary="North-central Germany preset bridging Minden and larger northern patterns.",
    ),
    SitePreset(
        id="hamburg",
        label="Hamburg",
        latitude=53.551,
        longitude=9.993,
        summary="Northern Germany metro preset for maritime cloud-influence context.",
    ),
    SitePreset(
        id="kiel",
        label="Kiel",
        latitude=54.323,
        longitude=10.122,
        summary="Northern coastal preset for Baltic-adjacent radiation comparison.",
    ),
    SitePreset(
        id="rostock",
        label="Rostock",
        latitude=54.092,
        longitude=12.099,
        summary="Northeast coastal preset for broader Germany and Baltic cloud influence.",
    ),
    SitePreset(
        id="nuremberg",
        label="Nuremberg",
        latitude=49.452,
        longitude=11.076,
        summary="Franconia preset for south-central Germany radiation context.",
    ),
]

SITE_PRESET_MAP = {preset.id: preset for preset in SITE_PRESETS}
