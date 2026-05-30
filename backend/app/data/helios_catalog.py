from __future__ import annotations

from datetime import UTC, datetime, timedelta

from app.core.spatial import VALIDATED_GERMANY_RENDER_BBOX
from app.schemas.catalog import (
    DataFamily,
    DecisionMatrixRow,
    FamilyOverview,
    FrameMetric,
    InterpretationNote,
    KeepStatus,
    ModelRole,
    TimelineFrame,
)

GERMANY_BBOX = VALIDATED_GERMANY_RENDER_BBOX
EUROPE_BBOX = (-11.0, 34.0, 31.0, 62.0)
BASE_TIME = datetime(2026, 3, 31, 7, 15, tzinfo=UTC)
SEQUENCE_ID = "de-morning-cycle"


def preview_path(product_id: str, family: DataFamily, frame: int | None = None) -> str:
    suffix = f"?family={family.value}"
    if frame is not None:
        suffix = f"{suffix}&frame={frame}"
    return f"/api/v1/products/{product_id}/preview{suffix}"


def frame_metrics(index: int) -> FrameMetric:
    cloud_coverage = 28 + (index * 7.5)
    cloud_top = 4.4 + (index * 0.35)
    radiation = max(140, 520 - (index * 36))
    note = [
        "Bright low cloud bank crossing northern Germany.",
        "Cloud edge sharpens over Lower Saxony and Schleswig-Holstein.",
        "Central Germany transitions into a mixed scene with textured mid-level cloud.",
        "South-western sector remains more open, preserving higher surface irradiance.",
        "Cloud top structure deepens, reducing direct radiation in the east.",
        "Higher cloud-top plume spreads into Bavaria with a stronger shadow footprint.",
        "Mask and top layers stay coherent, supporting explainable frame-to-frame interpretation.",
        "Radiation context shows the final supervisory dip that aligns with the visible cloud shield.",
    ][index]
    return FrameMetric(
        cloud_coverage_percent=round(cloud_coverage, 1),
        mean_cloud_top_km=round(cloud_top, 1),
        radiation_wm2=round(radiation, 1),
        scene_note=note,
    )


def timeline_frames(product_id: str, family: DataFamily) -> list[TimelineFrame]:
    frames: list[TimelineFrame] = []
    for index in range(8):
        timestamp = BASE_TIME - timedelta(minutes=(7 - index) * 15)
        frames.append(
            TimelineFrame(
                index=index,
                timestamp=timestamp,
                preview_url=preview_path(product_id, family, index),
                metrics=frame_metrics(index),
            )
        )
    return frames


COLLECTIONS = [
    FamilyOverview(
        id="msg-seviri-l15",
        data_family=DataFamily.SEVIRI,
        title="MSG/SEVIRI Level 1.5 imagery",
        plain_label="Raw cloud evolution",
        status=KeepStatus.CORE,
        role="Primary visual backbone",
        what_it_is="Geostationary multispectral imagery capturing full-disk cloud evolution with strong temporal continuity.",
        why_selected="It keeps the raw cloud texture, motion, edges, and day-to-night continuity that the forecasting model needs first.",
        role_in_model="Raw input branch for t+15 cloud evolution learning.",
        typical_form="Mission-native HRIT scenes with derived quicklooks for browsing.",
        model_role=ModelRole.RAW_INPUT,
        interpretation_notes=[
            InterpretationNote(
                title="What signal it gives",
                body="Frame-to-frame cloud evolution, cloud texture, and edge motion are directly visible here.",
            ),
            InterpretationNote(
                title="Known limitation",
                body="Imagery alone does not explicitly label cloud classes or cloud-top physics, so it benefits from structured overlays.",
            ),
        ],
        germany_note="Germany sits well inside the full-disk SEVIRI footprint, so ROI subsetting around German sites is natural.",
        preview_product_id="msg-seviri-de-20260331t0715z",
        accent="#1d5f7a",
    ),
    FamilyOverview(
        id="cloud-mask-type",
        data_family=DataFamily.CLOUD_MASK,
        title="Cloud Mask / Cloud Type",
        plain_label="Explicit scene structure",
        status=KeepStatus.CORE,
        role="Scene-structure prior",
        what_it_is="Cloud/no-cloud and broad cloud-regime descriptors derived from geostationary observations.",
        why_selected="It turns scene structure into something explicit and interpretable instead of asking the model to infer all of it from imagery alone.",
        role_in_model="Auxiliary supervision, filtering, and class-aware context.",
        typical_form="NetCDF science layers and transparent colorized overlays.",
        model_role=ModelRole.AUXILIARY_TARGET,
        interpretation_notes=[
            InterpretationNote(
                title="Why this matters",
                body="It clarifies where cloud is present and what broad regime dominates, which helps both model learning and user interpretation.",
            ),
            InterpretationNote(
                title="Known limitation",
                body="It simplifies scene complexity and should complement, not replace, the raw imagery branch.",
            ),
        ],
        germany_note="Cloud masks and classes are spatially meaningful over Germany and map cleanly into regional subsets.",
        preview_product_id="cloud-mask-de-20260331t0715z",
        accent="#4f7c45",
    ),
    FamilyOverview(
        id="cloud-top-analysis",
        data_family=DataFamily.CLOUD_TOP,
        title="Cloud Top / Cloud Analysis",
        plain_label="Physical cloud context",
        status=KeepStatus.CORE,
        role="Physics-aware context source",
        what_it_is="Cloud-top height, temperature, and related analysis fields that capture physical structure beyond visible texture.",
        why_selected="It is the strongest satellite-side replacement for the lost local vertical context while remaining explainable and scalable.",
        role_in_model="Physical context branch and auxiliary target for differentiating cloud regimes.",
        typical_form="NetCDF cloud-property layers, derived heatmaps, and summary statistics.",
        model_role=ModelRole.PHYSICAL_CONTEXT,
        interpretation_notes=[
            InterpretationNote(
                title="What weakness it solves",
                body="It helps separate clouds that may look visually similar but have very different vertical structure and radiative impact.",
            ),
            InterpretationNote(
                title="Known limitation",
                body="It does not reproduce ceilometer backscatter, so it should be presented as a partial proxy rather than a perfect replacement.",
            ),
        ],
        germany_note="Germany remains fully covered, making regional cloud-height summaries operationally useful for the project.",
        preview_product_id="cloud-top-de-20260331t0715z",
        accent="#b05a3b",
    ),
    FamilyOverview(
        id="cmsaf-sarah3",
        data_family=DataFamily.SARAH3,
        title="SARAH-3 surface solar radiation",
        plain_label="Radiation objective",
        status=KeepStatus.CORE,
        role="Radiation anchor and benchmark",
        what_it_is="A CM SAF surface solar radiation record that keeps the learning objective inside the EUMETSAT ecosystem.",
        why_selected="It supplies a defensible EUMETSAT-native radiation target and benchmark for training, evaluation, and sanity checks.",
        role_in_model="Radiation supervisory signal and benchmark branch.",
        typical_form="NetCDF time-series and map-ready summaries.",
        model_role=ModelRole.RADIATION_SIGNAL,
        interpretation_notes=[
            InterpretationNote(
                title="How this supports forecasting",
                body="It links the cloud-side signal back to the irradiance objective so the workbench remains forecasting-focused instead of purely descriptive.",
            ),
            InterpretationNote(
                title="Known limitation",
                body="It is a gridded satellite-derived record, not a plant-specific ground-truth sensor stream.",
            ),
        ],
        germany_note="Germany-focused subsets remain straightforward for benchmarking and context views.",
        preview_product_id="sarah3-de-20260331t0700z",
        accent="#d1962e",
    ),
]


DECISION_MATRIX = [
    DecisionMatrixRow(
        family=DataFamily.SEVIRI,
        label="MSG/SEVIRI L1.5 imagery",
        status=KeepStatus.CORE,
        what_it_gives="Raw multispectral cloud scenes with mature geostationary cadence.",
        role_in_skyfusion="Primary cloud evolution signal.",
        v1_decision="Keep now",
        reasoning="It provides the strongest raw visual backbone for t+15 cloud-motion learning and keeps the archive coherent.",
    ),
    DecisionMatrixRow(
        family=DataFamily.CLOUD_MASK,
        label="Cloud Mask / Cloud Type",
        status=KeepStatus.CORE,
        what_it_gives="Explicit cloud presence and regime labels.",
        role_in_skyfusion="Scene-structure prior and auxiliary target.",
        v1_decision="Keep now",
        reasoning="It reduces ambiguity and makes the model easier to interpret and defend.",
    ),
    DecisionMatrixRow(
        family=DataFamily.CLOUD_TOP,
        label="Cloud Top / Cloud Analysis",
        status=KeepStatus.CORE,
        what_it_gives="Cloud-top temperature, height, and related physical structure.",
        role_in_skyfusion="Physics-aware context source.",
        v1_decision="Keep now",
        reasoning="It is the best satellite-side proxy for vertical cloud context inside an EUMETSAT-only design.",
    ),
    DecisionMatrixRow(
        family=DataFamily.SARAH3,
        label="SARAH-3 radiation",
        status=KeepStatus.CORE,
        what_it_gives="Surface solar radiation target and benchmark.",
        role_in_skyfusion="Radiation supervisory signal.",
        v1_decision="Keep now",
        reasoning="It keeps the learning target inside the same ecosystem and supports training plus evaluation.",
    ),
    DecisionMatrixRow(
        family=DataFamily.AMV,
        label="Atmospheric Motion Vectors",
        status=KeepStatus.OPTIONAL,
        what_it_gives="Sparse vector motion and transport cues.",
        role_in_skyfusion="Advection prior if motion remains weak.",
        v1_decision="Optional later",
        reasoning="It adds something genuinely different but is sparser and more preprocessing-heavy than the four core families.",
    ),
    DecisionMatrixRow(
        family=DataFamily.RGB,
        label="RGB composites / quicklooks",
        status=KeepStatus.EXCLUDED,
        what_it_gives="Rendered views that are useful for QA and presentation.",
        role_in_skyfusion="Visualization support only.",
        v1_decision="Exclude from core",
        reasoning="They are valuable for previewing scenes but are not the strongest scientific source for model input.",
    ),
    DecisionMatrixRow(
        family=DataFamily.LI,
        label="LI lightning products",
        status=KeepStatus.FUTURE,
        what_it_gives="Lightning-focused severe weather indicators.",
        role_in_skyfusion="Future enrichment for specialized convection cases.",
        v1_decision="Future work",
        reasoning="Interesting for severe convection, but not central to the first Germany-focused solar nowcasting release.",
    ),
    DecisionMatrixRow(
        family=DataFamily.IRS,
        label="IRS sounding products",
        status=KeepStatus.FUTURE,
        what_it_gives="Thermodynamic context and richer atmospheric profiling.",
        role_in_skyfusion="Future physics enrichment.",
        v1_decision="Future work",
        reasoning="Promising, but heavier to ingest and not a clean version-1 replacement for local vertical sensors.",
    ),
    DecisionMatrixRow(
        family=DataFamily.LEO,
        label="LEO swath products",
        status=KeepStatus.EXCLUDED,
        what_it_gives="Additional orbital perspectives and specialized retrievals.",
        role_in_skyfusion="Possible multi-platform extension.",
        v1_decision="Exclude from core",
        reasoning="The geometry and fusion burden are too high for the first stable workbench.",
    ),
    DecisionMatrixRow(
        family=DataFamily.DCS,
        label="DCS and service payloads",
        status=KeepStatus.EXCLUDED,
        what_it_gives="Operational Meteosat service products.",
        role_in_skyfusion="System support, not model input.",
        v1_decision="Exclude from core",
        reasoning="Important operationally, but not the right product family for the initial forecasting interface.",
    ),
    DecisionMatrixRow(
        family=DataFamily.MICROPHYSICS,
        label="Richer cloud microphysics",
        status=KeepStatus.FUTURE,
        what_it_gives="Phase and refined cloud-property detail.",
        role_in_skyfusion="Future scientific refinement.",
        v1_decision="Future work",
        reasoning="Useful once the core four-family stack is stable, but too redundant for the first clean story.",
    ),
]
