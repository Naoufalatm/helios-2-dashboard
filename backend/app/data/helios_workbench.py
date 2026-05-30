from __future__ import annotations

from datetime import timedelta

from app.data.helios_catalog import BASE_TIME, COLLECTIONS, GERMANY_BBOX, SEQUENCE_ID, frame_metrics, preview_path
from app.schemas.catalog import (
    DataFamily,
    InterpretationNote,
    PayloadAccessStatus,
    WorkbenchBundle,
    WorkbenchFrame,
    WorkbenchFrameFamily,
)


WORKBENCH = WorkbenchBundle(
    sequence_id=SEQUENCE_ID,
    title="Germany morning transition workbench",
    focus_region="Germany preset ROI",
    germany_bbox=GERMANY_BBOX,
    helper_text=[
        InterpretationNote(
            title="What am I looking at?",
            body="A synchronized sequence that shows raw imagery, cloud structure, cloud-top context, and the radiation consequence side by side.",
        ),
        InterpretationNote(
            title="Why this matters for forecasting",
            body="The four selected families work together: one shows motion, one clarifies structure, one adds physics, and one keeps the irradiance objective visible.",
        ),
        InterpretationNote(
            title="How to read the workbench",
            body="Step the timeline or play the sequence. Compare the raw SEVIRI frame against the overlay layers, then check how the SARAH context responds.",
        ),
    ],
    frames=[
        WorkbenchFrame(
            index=index,
            timestamp=BASE_TIME - timedelta(minutes=(7 - index) * 15),
            label=(BASE_TIME - timedelta(minutes=(7 - index) * 15)).strftime("%H:%M UTC"),
            metrics=frame_metrics(index),
            families={
                DataFamily.SEVIRI: WorkbenchFrameFamily(
                    product_id="msg-seviri-de-20260331t0715z",
                    preview_url=preview_path("msg-seviri-de-20260331t0715z", DataFamily.SEVIRI, index),
                    access_status=PayloadAccessStatus.DOWNLOADABLE,
                    summary="Raw cloud evolution and texture for the active frame.",
                ),
                DataFamily.CLOUD_MASK: WorkbenchFrameFamily(
                    product_id="cloud-mask-de-20260331t0715z",
                    preview_url=preview_path("cloud-mask-de-20260331t0715z", DataFamily.CLOUD_MASK, index),
                    access_status=PayloadAccessStatus.METADATA_ONLY,
                    summary="Explicit cloud/no-cloud and regime overlay aligned to the same timestamp.",
                ),
                DataFamily.CLOUD_TOP: WorkbenchFrameFamily(
                    product_id="cloud-top-de-20260331t0715z",
                    preview_url=preview_path("cloud-top-de-20260331t0715z", DataFamily.CLOUD_TOP, index),
                    access_status=PayloadAccessStatus.RESTRICTED,
                    summary="Cloud-top context that highlights deeper and more radiatively disruptive structure.",
                ),
                DataFamily.SARAH3: WorkbenchFrameFamily(
                    product_id="sarah3-de-20260331t0700z",
                    preview_url=preview_path("sarah3-de-20260331t0700z", DataFamily.SARAH3, index),
                    access_status=PayloadAccessStatus.DOWNLOADABLE,
                    summary="Radiation context for judging the forecast-relevant consequence of the cloud scene.",
                ),
            },
        )
        for index in range(8)
    ],
    family_spotlights=COLLECTIONS,
)
