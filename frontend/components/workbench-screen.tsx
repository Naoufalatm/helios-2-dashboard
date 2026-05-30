"use client";

import { useMemo, useState } from "react";
import { keepPreviousData, useQuery } from "@tanstack/react-query";
import { BarChart3, Layers2, SunMedium } from "lucide-react";
import {
  Area,
  AreaChart,
  CartesianGrid,
  ReferenceDot,
  ReferenceLine,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from "recharts";

import { getWorkbenchCompare, getWorkbenchCompareBenchmark, getSeviriSequence, resolveApiAsset } from "@/lib/api";
import { parseCoordinateInput } from "@/lib/coordinates";
import { GeoImageViewer } from "@/components/geo-image-viewer";
import { EmptyState, LoadingCard, SectionHeading, statusLabel, statusTone } from "@/components/helios-ui";
import { formatDisplayDateTime, formatLocalTime, type TimePreset } from "@/lib/time";
import { useStableLatestWindows } from "@/lib/stable-latest-window";
import { CoordinateControl, LegendRow, SegmentedControl, SelectControl, TimeFilterControls } from "@/components/source-ui";
import type { GeoBBox, SequenceFrame, ViewerLegendItem, ViewerStat } from "@/lib/types";
import {
  buildSarahSiteDeltaStat,
  findWorkbenchAgreementStat,
  matchesWorkbenchCompareSelection,
  matchesWorkbenchRawSelection,
  predictedWorkbenchLegend,
} from "@/lib/workbench-view";

type CompareMode = "cloud_mask" | "cloud_top" | "sarah3";

const COMPARE_MODES: Array<{
  value: CompareMode;
  label: string;
  icon: typeof Layers2;
}> = [
  { value: "cloud_mask", label: "Raw vs Cloud Mask", icon: Layers2 },
  { value: "cloud_top", label: "Raw vs Cloud Top", icon: BarChart3 },
  { value: "sarah3", label: "Raw vs SARAH context", icon: SunMedium },
];

const RAW_VIEW_OPTIONS = [
  { value: "natural", label: "Natural Colour" },
  { value: "ir", label: "IR" },
  { value: "wv", label: "WV" },
  { value: "hrv", label: "HRV" },
];

const SCOPE_OPTIONS = [
  { value: "germany", label: "Germany" },
  { value: "globe", label: "Globe" },
];

const FALLBACK_SITE_OPTIONS = [
  { id: "buttenwiesen", label: "Buttenwiesen" },
  { id: "minden", label: "Minden" },
  { id: "freiburg", label: "Freiburg" },
];

function frameTimestamp(frame?: SequenceFrame | null) {
  return frame?.label_timestamp_utc ?? frame?.frame_timestamp_utc ?? frame?.timestamp ?? "";
}

function findFrameForTimestamp(dataFrames: SequenceFrame[], selectedTime?: string) {
  if (!dataFrames.length) return null;
  if (selectedTime) {
    const matched = dataFrames.find((frame) => frameTimestamp(frame) === selectedTime);
    if (matched) return matched;
  }
  return dataFrames[dataFrames.length - 1] ?? null;
}

function comparisonTitle(compareMode: CompareMode) {
  if (compareMode === "cloud_mask") return "Cloud Mask";
  if (compareMode === "cloud_top") return "Cloud Top Height";
  return "SARAH-3 SIS";
}

function WorkbenchViewerCard({
  eyebrow,
  title,
  timestamp,
  badges,
  imageUrl,
  frame,
  sharedViewBBox,
  onSharedViewBBoxChange,
  legendItems,
  legendLabel = "Color meaning",
  emptyTitle,
  emptyBody,
  caption,
}: {
  eyebrow: string;
  title: string;
  timestamp?: string | null;
  badges?: React.ReactNode;
  imageUrl?: string | null;
  frame?: SequenceFrame | null;
  sharedViewBBox?: GeoBBox | null;
  onSharedViewBBoxChange?: (bbox: GeoBBox) => void;
  legendItems?: ViewerLegendItem[];
  legendLabel?: string;
  emptyTitle: string;
  emptyBody: string;
  caption: string;
}) {
  return (
    <article className="workbench-viewer-card">
      <div className="workbench-viewer-header">
        <div>
          <p className="section-eyebrow">{eyebrow}</p>
          <h3>{title}</h3>
          <span>{timestamp ? formatDisplayDateTime(timestamp) : "Waiting for aligned frame"}</span>
        </div>
        {badges ? <div className="workbench-meta-row">{badges}</div> : null}
      </div>
      <div className="workbench-viewer-stage">
        {imageUrl ? (
          <GeoImageViewer
            src={resolveApiAsset(imageUrl)}
            alt={title}
            frame={frame}
            resetKey={`${frame?.product_id ?? "frame"}-${frameTimestamp(frame)}-${imageUrl}`}
            sharedViewBBox={sharedViewBBox}
            onSharedViewBBoxChange={onSharedViewBBoxChange}
          />
        ) : (
          <EmptyState title={emptyTitle} body={emptyBody} />
        )}
      </div>
      {legendItems?.length ? (
        <div className="workbench-viewer-legend">
          <p className="section-eyebrow">{legendLabel}</p>
          <LegendRow items={legendItems} />
        </div>
      ) : null}
      <p className="workbench-viewer-caption">{caption}</p>
    </article>
  );
}

function WorkbenchStatCard({ label, value, help }: ViewerStat) {
  return (
    <article className="workbench-stat-card">
      <span>{label}</span>
      <strong>{value}</strong>
      {help ? <p>{help}</p> : null}
    </article>
  );
}

export function WorkbenchScreen() {
  const [compareMode, setCompareMode] = useState<CompareMode>("cloud_mask");
  const [rawView, setRawView] = useState("natural");
  const [scope, setScope] = useState("germany");
  const [referenceSite, setReferenceSite] = useState("buttenwiesen");
  const [preset, setPreset] = useState<TimePreset>("latest");
  const [dateFrom, setDateFrom] = useState("");
  const [dateTo, setDateTo] = useState("");
  const [userSelectedTime, setUserSelectedTime] = useState("");
  const [latitude, setLatitude] = useState("");
  const [longitude, setLongitude] = useState("");
  const coordinate = parseCoordinateInput(latitude, longitude);

  const { latestSnapshotAt, timeWindow, seriesWindow } = useStableLatestWindows({
    preset,
    customDateFrom: dateFrom,
    customDateTo: dateTo,
    resetKeys: [compareMode, rawView, scope, referenceSite, userSelectedTime, coordinate.key],
  });
  const latestRefreshKey = preset === "latest" ? latestSnapshotAt : "manual";
  const rawWindowKey = JSON.stringify(timeWindow);
  const seriesWindowKey = JSON.stringify(seriesWindow);

  const rawQuery = useQuery({
    queryKey: ["workbench-raw", rawView, scope, rawWindowKey, latestRefreshKey, coordinate.key],
    enabled: !coordinate.error,
    placeholderData: keepPreviousData,
    refetchOnWindowFocus: false,
    queryFn: () =>
      getSeviriSequence({
        view_type: rawView,
        scope,
        count: 10,
        ...timeWindow,
        ...coordinate.query,
      }),
  });

  const rawData = matchesWorkbenchRawSelection(rawQuery.data, scope, coordinate.key) ? rawQuery.data : null;
  const rawFrames = useMemo(() => rawData?.frames ?? [], [rawData?.frames]);
  const rawFrameOptions = useMemo(
    () =>
      rawFrames.map((frame) => {
        const timestamp = frameTimestamp(frame);
        return {
          value: timestamp,
          label: formatDisplayDateTime(timestamp),
        };
      }),
    [rawFrames],
  );

  const effectiveSelectedTime = useMemo(() => {
    if (userSelectedTime && rawFrameOptions.some((option) => option.value === userSelectedTime)) {
      return userSelectedTime;
    }
    return frameTimestamp(rawFrames[rawData?.default_frame_index ?? rawFrames.length - 1] ?? null);
  }, [rawData?.default_frame_index, rawFrameOptions, rawFrames, userSelectedTime]);

  const activeRawFrame = useMemo(
    () => findFrameForTimestamp(rawFrames, effectiveSelectedTime),
    [effectiveSelectedTime, rawFrames],
  );
  const currentAnchorProductId = activeRawFrame?.product_id ?? null;
  const compareSelection = {
    scope,
    anchorTimestamp: effectiveSelectedTime || null,
    anchorProductId: currentAnchorProductId,
    coordinateKey: coordinate.key,
  };

  const compareQuery = useQuery({
    queryKey: [
      "workbench-compare",
      compareMode,
      rawView,
      scope,
      effectiveSelectedTime,
      currentAnchorProductId,
      rawWindowKey,
      compareMode === "sarah3" ? referenceSite : "no-site",
      compareMode === "sarah3" ? seriesWindowKey : "no-series",
      preset === "latest" ? rawQuery.dataUpdatedAt : "manual",
      coordinate.key,
    ],
    enabled: !coordinate.error && Boolean(currentAnchorProductId && effectiveSelectedTime),
    placeholderData: keepPreviousData,
    refetchOnWindowFocus: false,
    queryFn: () =>
      getWorkbenchCompare({
        compare_mode: compareMode,
        raw_view_type: rawView,
        scope,
        anchor_timestamp: effectiveSelectedTime,
        anchor_product_id: currentAnchorProductId ?? undefined,
        site_id: compareMode === "sarah3" ? referenceSite : undefined,
        date_from: "date_from" in timeWindow ? timeWindow.date_from : undefined,
        date_to: "date_to" in timeWindow ? timeWindow.date_to : undefined,
        series_date_from:
          compareMode === "sarah3" && "date_from" in seriesWindow ? seriesWindow.date_from : undefined,
        series_date_to:
          compareMode === "sarah3" && "date_to" in seriesWindow ? seriesWindow.date_to : undefined,
        ...coordinate.query,
      }),
  });
  const benchmarkQuery = useQuery({
    queryKey: [
      "workbench-compare-benchmark",
      compareMode,
      rawView,
      scope,
      effectiveSelectedTime,
      currentAnchorProductId,
      referenceSite,
      rawWindowKey,
      seriesWindowKey,
      preset === "latest" ? rawQuery.dataUpdatedAt : "manual",
      coordinate.key,
    ],
    enabled: !coordinate.error && compareMode === "sarah3" && Boolean(currentAnchorProductId && effectiveSelectedTime),
    placeholderData: keepPreviousData,
    refetchOnWindowFocus: false,
    queryFn: () =>
      getWorkbenchCompareBenchmark({
        compare_mode: compareMode,
        raw_view_type: rawView,
        scope,
        anchor_timestamp: effectiveSelectedTime,
        anchor_product_id: currentAnchorProductId ?? undefined,
        site_id: referenceSite,
        date_from: "date_from" in timeWindow ? timeWindow.date_from : undefined,
        date_to: "date_to" in timeWindow ? timeWindow.date_to : undefined,
        series_date_from: "date_from" in seriesWindow ? seriesWindow.date_from : undefined,
        series_date_to: "date_to" in seriesWindow ? seriesWindow.date_to : undefined,
        ...coordinate.query,
      }),
  });

  const compareData = matchesWorkbenchCompareSelection(compareQuery.data, compareSelection) ? compareQuery.data : null;
  const benchmarkData = matchesWorkbenchCompareSelection(benchmarkQuery.data, compareSelection)
    ? benchmarkQuery.data
    : null;
  const hasActiveSelection = Boolean(currentAnchorProductId && effectiveSelectedTime);
  const showRawLoading = !rawData && rawQuery.isFetching;
  const showRawError = rawQuery.isError && !rawData;
  const showCompareLoading = hasActiveSelection && !compareData && (compareQuery.isFetching || showRawLoading);
  const showCompareError = hasActiveSelection && compareQuery.isError && !compareData;
  const showBenchmarkLoading =
    compareMode === "sarah3" && hasActiveSelection && !benchmarkData && (benchmarkQuery.isFetching || showRawLoading);
  const showBenchmarkError = compareMode === "sarah3" && hasActiveSelection && benchmarkQuery.isError && !benchmarkData;
  const rawImageUrl = compareData?.anchor_frame_url ?? activeRawFrame?.preview_url ?? null;
  const officialFrame =
    compareMode === "sarah3"
      ? benchmarkData?.official_frame ?? benchmarkData?.compared_frame ?? null
      : compareData?.official_frame ?? compareData?.compared_frame ?? null;
  const predictedFrame = compareData?.predicted_frame ?? null;
  const predictedImageUrl = compareData?.predicted_frame_url ?? predictedFrame?.preview_url ?? null;
  const officialImageUrl =
    compareMode === "sarah3"
      ? benchmarkData?.official_frame_url ?? benchmarkData?.compared_frame_url ?? officialFrame?.preview_url ?? null
      : compareData?.official_frame_url ?? compareData?.compared_frame_url ?? officialFrame?.preview_url ?? null;
  const officialTimestamp =
    compareMode === "sarah3"
      ? benchmarkData?.official_timestamp_utc ?? officialFrame?.label_timestamp_utc ?? null
      : compareData?.official_timestamp_utc ??
        officialFrame?.label_timestamp_utc ??
        compareData?.compared_timestamp_utc ??
        null;
  const predictedCaption =
    compareData?.predicted_provenance_note ??
    predictedFrame?.note ??
    compareData?.compare_summary ??
    `The generated ${comparisonTitle(compareMode)} panel stays aligned to the selected SEVIRI anchor.`;
  const generatedBackendLabel =
    compareData?.generation_backend === "onnx_model"
      ? "ONNX model"
      : compareData?.generation_backend === "fast_proxy"
        ? "Fast proxy"
        : "Generated unavailable";
  const officialCaption =
    compareMode === "sarah3" && benchmarkQuery.isLoading && !benchmarkData
      ? "The official SARAH frame is loading separately so the generated panel can stay responsive."
      : (compareMode === "sarah3" ? benchmarkData?.official_provenance_note ?? benchmarkData?.provenance_note : compareData?.official_provenance_note ?? compareData?.provenance_note) ??
        officialFrame?.nearest_match_reason ??
        officialFrame?.note ??
        `The official ${comparisonTitle(compareMode)} panel exposes the closest real source frame against the selected SEVIRI anchor.`;
  const compareCaption =
    compareData?.compare_summary ??
    officialCaption ??
    predictedCaption ??
    "The selected workbench panels stay aligned to the active SEVIRI anchor.";
  const officialMatchLabel =
    officialFrame
      ? (compareMode === "sarah3" ? benchmarkData?.benchmark_lag_minutes === 0 : compareData?.match_type === "exact")
        ? "Official exact"
        : "Official nearest"
      : "Unavailable";
  const officialMatchPillClass =
    officialFrame
      ? (compareMode === "sarah3" ? benchmarkData?.benchmark_lag_minutes === 0 : compareData?.match_type === "exact")
        ? " exact"
        : " nearest"
      : " unavailable";

  const siteOptions = useMemo(
    () =>
      (compareData?.site_presets ?? FALLBACK_SITE_OPTIONS).map((presetOption) => ({
        value: presetOption.id,
        label: presetOption.label,
      })),
    [compareData?.site_presets],
  );

  const helperCards = compareData?.interpretation_cards ?? [];
  const compareStats = useMemo(() => compareData?.stats ?? [], [compareData?.stats]);
  const predictedLegend = useMemo(() => predictedWorkbenchLegend(compareData), [compareData]);
  const selectedPredictedSiteValue = useMemo(() => {
    const selectedTimestamp =
      compareData?.predicted_selected_series_timestamp_utc ??
      (compareData?.match_type === "generated" ? compareData?.selected_series_timestamp_utc ?? null : null);
    const series =
      compareData?.predicted_site_series?.length
        ? compareData.predicted_site_series
        : compareData?.match_type === "generated"
          ? compareData?.site_series ?? []
          : [];
    if (!selectedTimestamp || !series.length) {
      return null;
    }
    return series.find((point) => point.timestamp === selectedTimestamp)?.value ?? null;
  }, [compareData]);
  const selectedOfficialSiteValue = useMemo(() => {
    const selectedTimestamp =
      benchmarkData?.official_selected_series_timestamp_utc ??
      benchmarkData?.selected_series_timestamp_utc ??
      null;
    const series =
      benchmarkData?.official_site_series?.length
        ? benchmarkData.official_site_series
        : benchmarkData?.site_series?.length
          ? benchmarkData.site_series
          : [];
    if (!selectedTimestamp || !series.length) {
      return null;
    }
    return series.find((point) => point.timestamp === selectedTimestamp)?.value ?? null;
  }, [benchmarkData]);
  const agreementStat = useMemo(
    () =>
      compareMode === "sarah3"
        ? buildSarahSiteDeltaStat({
            predictedValue: selectedPredictedSiteValue,
            officialValue: selectedOfficialSiteValue,
          })
        : findWorkbenchAgreementStat(compareStats),
    [compareMode, compareStats, selectedOfficialSiteValue, selectedPredictedSiteValue],
  );
  const summaryCards = useMemo(() => {
    if (compareMode === "sarah3") {
      return [
        {
          label: "Raw view",
          value: RAW_VIEW_OPTIONS.find((option) => option.value === rawView)?.label ?? rawView,
          help: "SEVIRI remains the workbench anchor frame.",
        },
        {
          label: "Scope",
          value: scope === "globe" ? "Globe" : "Germany",
          help: "This choice drives the actual backend comparison scope.",
        },
        {
          label: "Official panel",
          value: officialFrame ? officialMatchLabel : "Unavailable",
          help:
            benchmarkData?.benchmark_lag_minutes !== null && benchmarkData?.benchmark_lag_minutes !== undefined
              ? `Official SARAH is ${benchmarkData.benchmark_lag_minutes} minutes away from the selected SEVIRI anchor.`
              : "The middle panel stays reserved for the official SARAH frame and never swaps in the generated image."
        },
        {
          label: "Generated panel",
          value: predictedFrame ? "Generated SARAH" : "Unavailable",
          help:
            compareData?.model_confidence !== null && compareData?.model_confidence !== undefined
              ? `Model confidence ${compareData.model_confidence.toFixed(2)}${compareData.model_version ? ` using ${compareData.model_version}` : ""}.`
              : "The third panel is reserved for the generated SARAH image instead of repeating the official frame.",
        },
        {
          label: "Prediction backend",
          value:
            compareData?.generation_backend
              ? compareData.generation_backend.replaceAll("_", " ")
              : "n/a",
          help:
            compareData?.generation_latency_ms !== null && compareData?.generation_latency_ms !== undefined
              ? `Prediction rendered in about ${compareData.generation_latency_ms} ms.`
              : "This tells you whether the fast panel came from an ONNX model or the deterministic proxy path.",
        },
        {
          label: "Benchmark lag",
          value:
            benchmarkQuery.isLoading && !benchmarkData
              ? "Loading"
              : benchmarkData?.benchmark_lag_minutes !== null && benchmarkData?.benchmark_lag_minutes !== undefined
                ? `${benchmarkData.benchmark_lag_minutes} min`
                : "n/a",
          help: "Difference between the selected SEVIRI anchor time and the official SARAH benchmark timestamp.",
        },
        {
          label: agreementStat?.label ?? "Site SIS delta",
          value:
            benchmarkQuery.isLoading && !benchmarkData
              ? "Loading"
              : agreementStat?.value ?? "n/a",
          help:
            agreementStat?.help ??
            "Generated minus official selected-site SIS when both the predicted and benchmark panels are available.",
        },
      ];
    }

    return [
      {
        label: "Raw view",
        value: RAW_VIEW_OPTIONS.find((option) => option.value === rawView)?.label ?? rawView,
        help: "SEVIRI remains the workbench anchor frame.",
      },
      {
        label: "Scope",
        value: scope === "globe" ? "Globe" : "Germany",
        help: "This choice drives the actual backend comparison scope.",
      },
      {
        label: "Official panel",
        value: officialFrame ? officialMatchLabel : "Unavailable",
        help:
          officialFrame
            ? "The middle panel stays reserved for the official source frame and never swaps in the generated image."
            : `No official ${comparisonTitle(compareMode)} frame was aligned closely enough for this anchor.`,
      },
      {
        label: "Generated panel",
        value: predictedFrame ? `Generated ${comparisonTitle(compareMode)}` : "Unavailable",
        help:
          compareData?.generation_method
            ? `Generation method: ${compareData.generation_method.replaceAll("_", " ")}.`
            : "The third panel is the generated prediction path for this compare mode.",
      },
      {
        label: "Official offset",
        value:
          officialFrame && compareData?.match_offset_minutes !== null && compareData?.match_offset_minutes !== undefined
            ? `${compareData.match_offset_minutes} min`
            : "n/a",
        help: "Difference between the selected SEVIRI anchor and the aligned official comparison product.",
      },
      {
        label: agreementStat?.label ?? "Agreement",
        value: agreementStat?.value ?? "n/a",
        help:
          agreementStat?.help ??
          "Shows a lightweight generated-vs-official delta when both panels are available for the selected compare mode.",
      },
      {
        label: "Prediction backend",
        value:
          compareData?.generation_backend
            ? compareData.generation_backend.replaceAll("_", " ")
            : "n/a",
        help:
          compareData?.generation_latency_ms !== null && compareData?.generation_latency_ms !== undefined
            ? `Generated in about ${compareData.generation_latency_ms} ms.`
            : "This tells you whether the generated panel came from the ONNX runtime or the fast proxy path.",
      },
      {
        label: "Confidence",
        value:
          compareData?.model_confidence !== null && compareData?.model_confidence !== undefined
            ? compareData.model_confidence.toFixed(2)
            : "n/a",
        help:
          compareData?.model_version
            ? `Current model version: ${compareData.model_version}.`
            : "Confidence is shown when the generated panel returns a scored prediction.",
      },
    ];
  }, [
    benchmarkData,
    benchmarkQuery.isLoading,
    compareData,
    compareMode,
    officialFrame,
    officialMatchLabel,
    predictedFrame,
    rawView,
    scope,
    agreementStat,
  ]);

  const predictedSeriesTimestamp =
    compareData?.predicted_selected_series_timestamp_utc ??
    (compareData?.match_type === "generated" ? compareData?.selected_series_timestamp_utc ?? null : null);
  const officialSeriesTimestamp =
    benchmarkData?.official_selected_series_timestamp_utc ??
    benchmarkData?.selected_series_timestamp_utc ??
    null;
  const predictedSeries = useMemo(
    () =>
      (
        compareData?.predicted_site_series?.length
          ? compareData.predicted_site_series
          : compareData?.match_type === "generated"
            ? compareData?.site_series ?? []
            : []
      ).map((point) => ({
        timestamp: point.timestamp,
        value: Number(point.value.toFixed(1)),
      })),
    [compareData],
  );
  const officialSeries = useMemo(
    () =>
      (
        benchmarkData?.official_site_series?.length
          ? benchmarkData.official_site_series
          : benchmarkData?.site_series?.length
            ? benchmarkData.site_series
            : []
      ).map((point) => ({
        timestamp: point.timestamp,
        value: Number(point.value.toFixed(1)),
      })),
    [benchmarkData],
  );
  const sarahSeries = useMemo(() => {
    const merged = new Map<string, { timestamp: string; predicted?: number; official?: number }>();
    for (const point of officialSeries) {
      merged.set(point.timestamp, { timestamp: point.timestamp, official: point.value });
    }
    for (const point of predictedSeries) {
      const current = merged.get(point.timestamp) ?? { timestamp: point.timestamp };
      current.predicted = point.value;
      merged.set(point.timestamp, current);
    }
    return [...merged.values()].sort((left, right) => left.timestamp.localeCompare(right.timestamp));
  }, [officialSeries, predictedSeries]);
  const highlightedPredictedPoint = useMemo(
    () => sarahSeries.find((point) => point.timestamp === predictedSeriesTimestamp && point.predicted !== undefined) ?? null,
    [predictedSeriesTimestamp, sarahSeries],
  );
  const highlightedOfficialPoint = useMemo(
    () => sarahSeries.find((point) => point.timestamp === officialSeriesTimestamp && point.official !== undefined) ?? null,
    [officialSeriesTimestamp, sarahSeries],
  );
  const helperToneClass = (tone?: string | null) => {
    if (!tone) return "";
    return ` tone-${tone.replaceAll("_", "-")}`;
  };
  const workbenchViewResetKey = `${scope}|${compareMode}|${rawView}|${effectiveSelectedTime}|${activeRawFrame?.product_id ?? ""}|${coordinate.key}`;
  const [germanySharedViewState, setGermanySharedViewState] = useState<{
    key: string;
    bbox: GeoBBox | null;
  }>({ key: "", bbox: null });
  const germanySharedViewBBox = germanySharedViewState.key === workbenchViewResetKey ? germanySharedViewState.bbox : null;
  const handleGermanySharedViewChange = (bbox: GeoBBox) => {
    setGermanySharedViewState({ key: workbenchViewResetKey, bbox });
  };

  return (
    <div className="page-stack">
      <section className="panel workbench-panel">
        <SectionHeading
          eyebrow="Analysis workbench"
          title="Inspect the selected stack side by side"
          description="The workbench now compares one anchored SEVIRI frame against one aligned live layer, with explicit exact-vs-nearest timing and synchronized SARAH site context."
        />

        <div className="source-toolbar panel-dark workbench-toolbar">
          <SegmentedControl
            label="Compare mode"
            value={compareMode}
            onChange={(value) => setCompareMode(value as CompareMode)}
            options={COMPARE_MODES.map(({ value, label }) => ({ value, label }))}
          />
          <SegmentedControl label="Raw view" value={rawView} onChange={setRawView} options={RAW_VIEW_OPTIONS} />
          <SegmentedControl label="Scope" value={scope} onChange={setScope} options={SCOPE_OPTIONS} />
          <TimeFilterControls
            preset={preset}
            onPresetChange={setPreset}
            dateFrom={dateFrom}
            dateTo={dateTo}
            onDateFromChange={setDateFrom}
            onDateToChange={setDateTo}
          />
          <CoordinateControl
            latitude={latitude}
            longitude={longitude}
            onLatitudeChange={setLatitude}
            onLongitudeChange={setLongitude}
          />
          {compareMode === "sarah3" ? (
            <SelectControl label="Reference site" value={referenceSite} onChange={setReferenceSite} options={siteOptions} />
          ) : null}
          <SelectControl
            label="Frame timestamp"
            value={effectiveSelectedTime}
            onChange={setUserSelectedTime}
            options={rawFrameOptions}
          />
        </div>

        {coordinate.error ? <EmptyState title="Coordinate needs attention" body={coordinate.error} /> : null}
        {showRawLoading ? <LoadingCard /> : null}
        {showRawError ? (
          <EmptyState
            title="Workbench raw imagery unavailable"
            body={(rawQuery.error as Error).message || "The workbench could not load the live SEVIRI sequence."}
          />
        ) : null}

        {!showRawLoading && !showRawError && rawData ? (
          <>
            <div className="workbench-grid enhanced">
              <WorkbenchViewerCard
                eyebrow="Raw anchor"
                title={`SEVIRI ${RAW_VIEW_OPTIONS.find((option) => option.value === rawView)?.label ?? rawView}`}
                timestamp={frameTimestamp(activeRawFrame)}
                frame={activeRawFrame}
                sharedViewBBox={scope === "germany" ? germanySharedViewBBox : null}
                onSharedViewBBoxChange={scope === "germany" ? handleGermanySharedViewChange : undefined}
                badges={
                  activeRawFrame ? (
                    <>
                      <span className={`status-pill ${statusTone(activeRawFrame.access_status)}`}>
                        {statusLabel(activeRawFrame.access_status)}
                      </span>
                      <span className="workbench-alignment-pill exact">Anchor frame</span>
                      {rawQuery.isFetching && rawData ? <span className="status-pill tone-metadata">Refreshing</span> : null}
                    </>
                  ) : null
                }
                imageUrl={rawImageUrl}
                emptyTitle="No raw frame available"
                emptyBody="The selected workbench window did not return a SEVIRI anchor frame."
                caption={activeRawFrame?.note ?? rawData?.quiet_note ?? rawData?.summary ?? "The selected SEVIRI anchor stays in sync with the active workbench comparison."}
              />

              {compareMode === "sarah3" ? (
                <>
                  {showBenchmarkLoading ? (
                    <LoadingCard />
                  ) : showBenchmarkError ? (
                    <EmptyState
                      title="Official SARAH unavailable"
                      body={(benchmarkQuery.error as Error).message || "The official SARAH frame could not be aligned to the selected frame."}
                    />
                  ) : (
                    <WorkbenchViewerCard
                      eyebrow="Official SARAH"
                      title="Official SARAH"
                      timestamp={officialTimestamp}
                      frame={officialFrame}
                      sharedViewBBox={scope === "germany" ? germanySharedViewBBox : null}
                      onSharedViewBBoxChange={scope === "germany" ? handleGermanySharedViewChange : undefined}
                      badges={
                        <>
                          {officialFrame ? (
                            <span className={`status-pill ${statusTone(officialFrame.access_status)}`}>
                              {statusLabel(officialFrame.access_status)}
                            </span>
                          ) : null}
                          <span className="workbench-alignment-pill benchmark">Official SARAH</span>
                          <span className={`workbench-alignment-pill${officialMatchPillClass}`}>{officialMatchLabel}</span>
                          {benchmarkQuery.isFetching && benchmarkData ? <span className="status-pill tone-metadata">Refreshing</span> : null}
                        </>
                      }
                      imageUrl={officialImageUrl}
                      emptyTitle="No official SARAH available"
                      emptyBody="The live SARAH collection did not return an official frame for this anchor window."
                      caption={officialCaption}
                    />
                  )}
                </>
              ) : showCompareLoading ? (
                <LoadingCard />
              ) : showCompareError ? (
                <EmptyState
                  title="Official panel unavailable"
                  body={(compareQuery.error as Error).message || "The official comparison layer could not be aligned to the selected frame."}
                />
              ) : (
                <WorkbenchViewerCard
                  eyebrow={`Official ${comparisonTitle(compareMode)}`}
                  title={`Official ${comparisonTitle(compareMode)}`}
                  timestamp={officialTimestamp}
                  frame={officialFrame}
                  sharedViewBBox={scope === "germany" ? germanySharedViewBBox : null}
                  onSharedViewBBoxChange={scope === "germany" ? handleGermanySharedViewChange : undefined}
                  badges={
                    <>
                      {officialFrame ? (
                        <span className={`status-pill ${statusTone(officialFrame.access_status)}`}>
                          {statusLabel(officialFrame.access_status)}
                        </span>
                      ) : null}
                      <span className={`workbench-alignment-pill${officialMatchPillClass}`}>{officialMatchLabel}</span>
                      {compareQuery.isFetching && compareData ? <span className="status-pill tone-metadata">Refreshing</span> : null}
                    </>
                  }
                  imageUrl={officialImageUrl}
                  emptyTitle={`No official ${comparisonTitle(compareMode)} available`}
                  emptyBody={`The selected frame did not resolve to an aligned official ${comparisonTitle(compareMode)} product in the active live window.`}
                  caption={officialCaption}
                />
              )}

              {showCompareLoading ? (
                <LoadingCard />
              ) : showCompareError ? (
                <EmptyState
                  title="Generated panel unavailable"
                  body={(compareQuery.error as Error).message || "The generated comparison layer could not be aligned to the selected frame."}
                />
              ) : (
                <WorkbenchViewerCard
                  eyebrow={`Generated ${comparisonTitle(compareMode)}`}
                  title={`Generated ${comparisonTitle(compareMode)}`}
                  timestamp={compareData?.predicted_timestamp_utc ?? null}
                  frame={predictedFrame}
                  sharedViewBBox={scope === "germany" ? germanySharedViewBBox : null}
                  onSharedViewBBoxChange={scope === "germany" ? handleGermanySharedViewChange : undefined}
                  badges={
                    <>
                      {predictedFrame ? (
                        <span className={`status-pill ${statusTone(predictedFrame.access_status)}`}>
                          {statusLabel(predictedFrame.access_status)}
                        </span>
                      ) : null}
                      <span className="workbench-alignment-pill predicted">{`Generated ${comparisonTitle(compareMode)}`}</span>
                      <span className="workbench-alignment-pill generated">{generatedBackendLabel}</span>
                      {compareQuery.isFetching && compareData ? <span className="status-pill tone-metadata">Refreshing</span> : null}
                    </>
                  }
                  imageUrl={predictedImageUrl}
                  legendItems={predictedLegend}
                  legendLabel="Generated color meaning"
                  emptyTitle={`No generated ${comparisonTitle(compareMode)} available`}
                  emptyBody={`The generated ${comparisonTitle(compareMode)} panel did not return a prediction for this anchor time.`}
                  caption={predictedCaption}
                />
              )}
            </div>

            <div className="workbench-summary-grid">
              {summaryCards.map((card) => (
                <WorkbenchStatCard key={`${card.label}-${card.value}`} {...card} />
              ))}
            </div>

            <div className="timeline-rail workbench-timeline">
              {rawFrames.map((frame) => {
                const timestamp = frameTimestamp(frame);
                return (
                  <button
                    key={`${frame.product_id}-${timestamp}`}
                    type="button"
                    className={`timeline-chip${timestamp === effectiveSelectedTime ? " active" : ""}`}
                    onClick={() => setUserSelectedTime(timestamp)}
                  >
                    <strong>{formatLocalTime(timestamp, { showZoneLabel: true })}</strong>
                    <span>{formatDisplayDateTime(timestamp)}</span>
                  </button>
                );
              })}
            </div>
          </>
        ) : null}
      </section>

      <section className="panel workbench-analysis-panel">
        <SectionHeading
          eyebrow="Interpretation helper"
          title="How to read the selected frame"
          description={
            compareData?.compare_summary ??
            rawData?.quiet_note ??
            "The helper cards adapt to the selected raw view, scope, comparison family, and aligned timestamp."
          }
        />

        <div className="workbench-analysis-grid">
          <div className="workbench-helper-grid">
            {helperCards.map((card) => (
              <article
                key={`${card.eyebrow}-${card.title}`}
                className={`workbench-helper-card${helperToneClass(card.tone)}`}
              >
                <p>{card.eyebrow}</p>
                <h3>{card.title}</h3>
                <span>{card.body}</span>
              </article>
            ))}
          </div>

          <div className="workbench-side-stack">
            <div className="workbench-legend-panel">
              <p className="section-eyebrow">Legend guide</p>
              <h3>{comparisonTitle(compareMode)}</h3>
              <p className="workbench-side-copy">
                The legend and mini stats below always come from the aligned comparison response rather than a separate page-specific fetch.
              </p>
              <LegendRow items={compareData?.legend ?? []} />
            </div>

            {compareMode === "sarah3" ? (
              <div className="workbench-chart-card">
                <div className="chart-card-header">
                  <div>
                    <p className="section-eyebrow">Reference site series</p>
                    <h3>SARAH official vs generated</h3>
                  </div>
                </div>
                {compareData ? (
                  <>
                    <div className="chart-focus-meta">
                      <span className="chart-focus-pill benchmark">Official SARAH</span>
                      <span className="chart-focus-pill predicted">Generated SARAH</span>
                      <span className="chart-focus-pill subtle">
                        {compareData.anchor_timestamp_utc
                          ? `Anchor ${formatDisplayDateTime(compareData.anchor_timestamp_utc)}`
                          : "Anchor pending"}
                      </span>
                      <span className="chart-focus-pill subtle">
                        {predictedSeriesTimestamp
                          ? `Generated point ${formatDisplayDateTime(predictedSeriesTimestamp)}`
                          : "Generated point pending"}
                      </span>
                      <span className="chart-focus-pill subtle">
                        {officialSeriesTimestamp
                          ? `Official point ${formatDisplayDateTime(officialSeriesTimestamp)}`
                          : "Official point pending"}
                      </span>
                    </div>
                    <p className="chart-focus-copy">
                      The blue series follows the official SARAH track and the gold series follows the generated SARAH frame,
                      so source lag stays visible instead of being hidden behind a forced match.
                    </p>
                  </>
                ) : null}
                {compareQuery.isLoading ? (
                  <LoadingCard />
                ) : sarahSeries.length ? (
                  <div className="chart-wrap">
                    <ResponsiveContainer width="100%" height={300}>
                      <AreaChart data={sarahSeries}>
                        <defs>
                          <linearGradient id="workbenchSarahArea" x1="0" y1="0" x2="0" y2="1">
                            <stop offset="0%" stopColor="#f3d56f" stopOpacity={0.82} />
                            <stop offset="100%" stopColor="#2d86a2" stopOpacity={0.08} />
                          </linearGradient>
                          <linearGradient id="workbenchSarahOfficialArea" x1="0" y1="0" x2="0" y2="1">
                            <stop offset="0%" stopColor="#86b8ff" stopOpacity={0.42} />
                            <stop offset="100%" stopColor="#86b8ff" stopOpacity={0.04} />
                          </linearGradient>
                        </defs>
                        <CartesianGrid stroke="rgba(218,236,248,0.10)" vertical={false} />
                        <XAxis
                          dataKey="timestamp"
                          minTickGap={32}
                          tick={{ fill: "rgba(218,236,248,0.72)", fontSize: 12 }}
                          tickFormatter={(value) => formatLocalTime(String(value))}
                        />
                        <YAxis tick={{ fill: "rgba(218,236,248,0.72)", fontSize: 12 }} />
                        <Tooltip
                          labelFormatter={(value) => formatDisplayDateTime(String(value))}
                          contentStyle={{
                            background: "rgba(7, 17, 29, 0.92)",
                            border: "1px solid rgba(144, 196, 224, 0.18)",
                            borderRadius: 16,
                            color: "#f3f8fd",
                          }}
                        />
                        {officialSeriesTimestamp ? (
                          <ReferenceLine
                            x={officialSeriesTimestamp}
                            stroke="#86b8ff"
                            strokeDasharray="4 4"
                            label={{ value: "Official", position: "top", fill: "#86b8ff", fontSize: 12 }}
                          />
                        ) : null}
                        {predictedSeriesTimestamp ? (
                          <ReferenceLine
                            x={predictedSeriesTimestamp}
                            stroke="#f3d56f"
                            strokeDasharray="3 3"
                            label={{ value: "Generated", position: "top", fill: "#f3d56f", fontSize: 12 }}
                          />
                        ) : null}
                        {highlightedOfficialPoint ? (
                          <ReferenceDot
                            x={highlightedOfficialPoint.timestamp}
                            y={highlightedOfficialPoint.official ?? 0}
                            r={5.5}
                            fill="#86b8ff"
                            stroke="#07111d"
                            strokeWidth={2}
                          />
                        ) : null}
                        {highlightedPredictedPoint ? (
                          <ReferenceDot
                            x={highlightedPredictedPoint.timestamp}
                            y={highlightedPredictedPoint.predicted ?? 0}
                            r={5.5}
                            fill="#f3d56f"
                            stroke="#07111d"
                            strokeWidth={2}
                          />
                        ) : null}
                        <Area
                          type="monotone"
                          dataKey="official"
                          stroke="#86b8ff"
                          strokeWidth={2}
                          fill="url(#workbenchSarahOfficialArea)"
                          connectNulls
                        />
                        <Area
                          type="monotone"
                          dataKey="predicted"
                          stroke="#f3d56f"
                          strokeWidth={2.4}
                          fill="url(#workbenchSarahArea)"
                          connectNulls
                        />
                      </AreaChart>
                    </ResponsiveContainer>
                  </div>
                ) : (
                  <EmptyState
                    title="Map-only context"
                    body="No site series was extracted for this window, so the SARAH comparison should be read in map-first mode."
                  />
                )}
              </div>
            ) : (
              <div className="workbench-alignment-card">
                <p className="section-eyebrow">Compared panel notes</p>
                <h3>{comparisonTitle(compareMode)}</h3>
                <p className="workbench-side-copy">{compareData?.compare_summary ?? compareCaption}</p>
                <div className="workbench-stat-list">
                  {compareStats.slice(0, 4).map((stat) => (
                    <div key={`${stat.label}-${stat.value}`} className="workbench-stat-list-row">
                      <strong>{stat.label}</strong>
                      <span>{stat.value}</span>
                    </div>
                  ))}
                </div>
              </div>
            )}
          </div>
        </div>
      </section>
    </div>
  );
}
