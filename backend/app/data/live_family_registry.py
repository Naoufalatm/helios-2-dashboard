from __future__ import annotations

from dataclasses import dataclass

from app.schemas.catalog import DataFamily, KeepStatus, ModelRole


@dataclass(frozen=True)
class LiveCollectionSource:
    collection_id: str
    product_type: str
    preferred_for_timeline: bool = False
    wms_layer: str | None = None


@dataclass(frozen=True)
class LiveFamilyDefinition:
    family: DataFamily
    title: str
    model_role: ModelRole
    keep_status: KeepStatus
    search_sources: tuple[LiveCollectionSource, ...]
    primary_collection_id: str
    default_time_coverage: str
    default_resolution: str
    default_spatial_coverage: str
    germany_note: str
    interpretation_summary: str
    why_selected: str
    why_not_others: str
    what_it_is: str
    why_it_matters: str
    limitations: str
    file_format_hint: str
    wms_layer: str | None = None


LIVE_FAMILY_REGISTRY: dict[DataFamily, LiveFamilyDefinition] = {
    DataFamily.SEVIRI: LiveFamilyDefinition(
        family=DataFamily.SEVIRI,
        title="MSG/SEVIRI Level 1.5 imagery",
        model_role=ModelRole.RAW_INPUT,
        keep_status=KeepStatus.CORE,
        search_sources=(
            LiveCollectionSource(
                collection_id="EO:EUM:DAT:MSG:HRSEVIRI",
                product_type="Level 1.5 imagery",
                preferred_for_timeline=True,
                wms_layer="msg_fes:ir108",
            ),
            LiveCollectionSource(
                collection_id="EO:EUM:DAT:MSG:MSG15-RSS",
                product_type="Rapid Scan imagery",
                wms_layer="msg_rss:rgb_natural_nrt",
            ),
        ),
        primary_collection_id="EO:EUM:DAT:MSG:HRSEVIRI",
        default_time_coverage="15-minute cadence",
        default_resolution="3 km full disk / 1 km HRV context",
        default_spatial_coverage="Europe within Meteosat full-disk view",
        germany_note="Germany is well inside the Meteosat full-disk coverage used by the chosen MSG/SEVIRI imagery family.",
        interpretation_summary="Real MSG/SEVIRI Level 1.5 imagery providing the raw cloud-evolution signal for Germany and upstream sectors.",
        why_selected="SEVIRI remains the visual backbone because it preserves the raw cloud texture, motion, and edge structure needed for forecasting.",
        why_not_others="Rendered RGB products are useful for QA, but they discard multispectral flexibility and are not the best scientific backbone.",
        what_it_is="Operational MSG/SEVIRI Level 1.5 geostationary imagery from the EUMETSAT Data Store.",
        why_it_matters="It gives the workbench the direct cloud-motion signal that short-horizon solar forecasting depends on.",
        limitations="Imagery alone does not explicitly label cloud class or cloud-top physics, so it benefits from structured companion products.",
        file_format_hint="MSGNative / mission-native imagery package",
        wms_layer="msg_fes:ir108",
    ),
    DataFamily.CLOUD_MASK: LiveFamilyDefinition(
        family=DataFamily.CLOUD_MASK,
        title="Cloud Mask / Cloud Type",
        model_role=ModelRole.AUXILIARY_TARGET,
        keep_status=KeepStatus.CORE,
        search_sources=(
            LiveCollectionSource(
                collection_id="EO:EUM:DAT:MSG:CLM",
                product_type="Cloud mask",
                preferred_for_timeline=True,
                wms_layer="msg_fes:clm",
            ),
            LiveCollectionSource(
                collection_id="EO:EUM:DAT:0680",
                product_type="Cloud type equivalent",
            ),
        ),
        primary_collection_id="EO:EUM:DAT:MSG:CLM",
        default_time_coverage="15-minute alignment",
        default_resolution="3 km class mask",
        default_spatial_coverage="Germany and neighboring upstream sectors",
        germany_note="Cloud mask and cloud-type families are valid over Germany; the workbench prefers MSG cloud mask for cadence alignment.",
        interpretation_summary="Operational cloud mask and cloud-type products that turn scene structure into an explicit, interpretable signal.",
        why_selected="This family reduces ambiguity by making cloud presence and regime more explicit than raw imagery alone can provide.",
        why_not_others="Richer microphysics can refine the picture later, but the first stable version benefits more from a clear scene-structure layer.",
        what_it_is="A family that groups live cloud mask and cloud-type products into one explainable structure-focused layer.",
        why_it_matters="It helps users and models understand where cloud is present and how the scene is partitioned.",
        limitations="The current synchronized workbench uses cloud mask as the live representative product because it aligns best with MSG imagery cadence.",
        file_format_hint="NetCDF and structured classification layers",
        wms_layer="msg_fes:clm",
    ),
    DataFamily.CLOUD_TOP: LiveFamilyDefinition(
        family=DataFamily.CLOUD_TOP,
        title="Cloud Top / Cloud Analysis",
        model_role=ModelRole.PHYSICAL_CONTEXT,
        keep_status=KeepStatus.CORE,
        search_sources=(
            LiveCollectionSource(
                collection_id="EO:EUM:DAT:MSG:CTH",
                product_type="Cloud top height",
                preferred_for_timeline=True,
                wms_layer="msg_fes:cth",
            ),
            LiveCollectionSource(
                collection_id="EO:EUM:DAT:0681",
                product_type="Cloud top temperature and height",
            ),
        ),
        primary_collection_id="EO:EUM:DAT:MSG:CTH",
        default_time_coverage="15-minute aligned snapshots",
        default_resolution="3 km cloud-top analysis",
        default_spatial_coverage="Germany and broader central-Europe upstream context",
        germany_note="Cloud-top products support Germany and remain useful for regional physical context around the project ROI.",
        interpretation_summary="Live cloud-top products that add physical structure beyond the visible cloud texture.",
        why_selected="This family is the most defensible satellite-side source of physical cloud context in a strict EUMETSAT-only rebuild.",
        why_not_others="IRS and richer cloud microphysics remain valuable later, but they increase complexity before the core four-family story is stable.",
        what_it_is="Cloud-top height and related cloud-analysis products retrieved directly from EUMETSAT collections.",
        why_it_matters="It helps distinguish shallow and deeper systems that may look visually similar but differ radiatively.",
        limitations="Live previews use the cloud-top height view; deeper physical statistics are limited unless the raw science payload is processed offline.",
        file_format_hint="NetCDF cloud-property layers",
        wms_layer="msg_fes:cth",
    ),
    DataFamily.SARAH3: LiveFamilyDefinition(
        family=DataFamily.SARAH3,
        title="SARAH-3 surface solar radiation",
        model_role=ModelRole.RADIATION_SIGNAL,
        keep_status=KeepStatus.CORE,
        search_sources=(
            LiveCollectionSource(
                collection_id="EO:EUM:DAT:0863",
                product_type="Surface solar radiation",
                preferred_for_timeline=True,
            ),
        ),
        primary_collection_id="EO:EUM:DAT:0863",
        default_time_coverage="Daily radiation context",
        default_resolution="Climate data record grid",
        default_spatial_coverage="Germany-ready regional radiation context",
        germany_note="The selected SARAH-3 collection supports Germany as a valid part of its intended coverage and benchmarking scope.",
        interpretation_summary="CM SAF SARAH-3 products providing the radiation objective and benchmark inside the same EUMETSAT ecosystem.",
        why_selected="SARAH-3 keeps the learning target and benchmark inside the EUMETSAT/CM SAF stack, which strengthens the supervisor story.",
        why_not_others="It is more directly aligned with the irradiance objective than adding visually attractive but less task-relevant product families first.",
        what_it_is="A live SARAH-3 collection used as the radiation anchor for the dashboard and the model story.",
        why_it_matters="It keeps the workbench tied to the quantity that matters most for solar forecasting: surface radiation impact.",
        limitations="WMS preview support is not available in the configured EUMETView layer set, so live preview falls back to metadata-aware server rendering.",
        file_format_hint="NetCDF radiation product",
    ),
    DataFamily.AMV: LiveFamilyDefinition(
        family=DataFamily.AMV,
        title="Atmospheric Motion Vectors",
        model_role=ModelRole.OPTIONAL_MOTION,
        keep_status=KeepStatus.OPTIONAL,
        search_sources=(
            LiveCollectionSource(
                collection_id="EO:EUM:DAT:1083",
                product_type="Atmospheric motion vectors",
            ),
        ),
        primary_collection_id="EO:EUM:DAT:1083",
        default_time_coverage="Sparse motion context",
        default_resolution="Vector product",
        default_spatial_coverage="MSG rapid-scan context",
        germany_note="AMV remains optional and is not used in the current live workbench bundle.",
        interpretation_summary="Optional motion-prior family for future extension if explicit advection support is still needed.",
        why_selected="AMV adds a genuinely different signal, but it remains a later extension because it is sparse and preprocessing-heavy.",
        why_not_others="The first version prioritizes the four denser, more immediately complementary families.",
        what_it_is="Atmospheric motion vectors derived from tracked cloud or water-vapour features.",
        why_it_matters="Useful if explicit motion support remains a weakness after the stable four-family build.",
        limitations="Not part of the current live UI flow.",
        file_format_hint="Vector observation product",
    ),
}

PRIMARY_FAMILIES = (
    DataFamily.SEVIRI,
    DataFamily.CLOUD_MASK,
    DataFamily.CLOUD_TOP,
    DataFamily.SARAH3,
)

COLLECTION_TO_FAMILY = {
    source.collection_id: family
    for family, definition in LIVE_FAMILY_REGISTRY.items()
    for source in definition.search_sources
}
