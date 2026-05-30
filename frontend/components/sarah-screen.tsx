"use client";

import Link from "next/link";
import { useMemo, useState } from "react";
import { keepPreviousData, useQuery } from "@tanstack/react-query";
import { Area, AreaChart, CartesianGrid, ReferenceDot, ReferenceLine, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";

import { getSarahMap, getSarahTimeseries, resolveApiAsset } from "@/lib/api";
import { parseCoordinateInput } from "@/lib/coordinates";
import { GeoImageViewer } from "@/components/geo-image-viewer";
import { formatDisplayDateTime, formatLocalTime, type TimePreset } from "@/lib/time";
import { useStableLatestWindows } from "@/lib/stable-latest-window";
import { EmptyState } from "@/components/helios-ui";
import {
  AvailabilityBanner,
  CoordinateControl,
  InterpretationPanel,
  LegendRow,
  SegmentedControl,
  SelectControl,
  SourceHero,
  SourceLoadingState,
  TimeFilterControls,
} from "@/components/source-ui";

export function SarahScreen() {
  const [site, setSite] = useState("buttenwiesen");
  const [regionMode, setRegionMode] = useState("site");
  const [preset, setPreset] = useState<TimePreset>("latest");
  const [dateFrom, setDateFrom] = useState("");
  const [dateTo, setDateTo] = useState("");
  const [userSelectedTime, setUserSelectedTime] = useState<string>("");
  const [latitude, setLatitude] = useState("");
  const [longitude, setLongitude] = useState("");
  const coordinate = parseCoordinateInput(latitude, longitude);
  const { latestSnapshotAt, timeWindow, seriesWindow } = useStableLatestWindows({
    preset,
    customDateFrom: dateFrom,
    customDateTo: dateTo,
    resetKeys: [site, regionMode, userSelectedTime, coordinate.key],
  });
  const latestRefreshKey = preset === "latest" ? latestSnapshotAt : "manual";

  const mapQuery = useQuery({
    queryKey: ["sarah-map", site, regionMode, preset, dateFrom, dateTo, userSelectedTime, latestRefreshKey, coordinate.key],
    enabled: !coordinate.error,
    placeholderData: keepPreviousData,
    refetchOnWindowFocus: false,
    queryFn: () =>
      getSarahMap({
        site_id: site,
        region_mode: regionMode,
        ...timeWindow,
        frame_timestamp: userSelectedTime || undefined,
        variable: "sis",
        ...coordinate.query,
      }),
  });

  const availableTimes = useMemo(
    () => mapQuery.data?.available_timestamps ?? mapQuery.data?.time_options.map((option) => option.timestamp) ?? [],
    [mapQuery.data],
  );
  const effectiveSelectedTime = useMemo(() => {
    if (userSelectedTime && availableTimes.includes(userSelectedTime)) {
      return userSelectedTime;
    }
    return mapQuery.data?.label_timestamp_utc ?? mapQuery.data?.selected_timestamp_utc ?? "";
  }, [availableTimes, mapQuery.data, userSelectedTime]);

  const timeseriesQuery = useQuery({
    queryKey: [
      "sarah-timeseries",
      site,
      regionMode,
      preset,
      dateFrom,
      dateTo,
      effectiveSelectedTime,
      JSON.stringify(seriesWindow),
      latestRefreshKey,
      coordinate.key,
    ],
    enabled: !coordinate.error,
    placeholderData: keepPreviousData,
    refetchOnWindowFocus: false,
    queryFn: () =>
      getSarahTimeseries({
        site_id: site,
        region_mode: regionMode,
        date_from: "date_from" in seriesWindow ? seriesWindow.date_from : undefined,
        date_to: "date_to" in seriesWindow ? seriesWindow.date_to : undefined,
        selected_timestamp: effectiveSelectedTime || undefined,
        latest: preset === "latest",
        variable: "sis",
        ...coordinate.query,
      }),
  });

  const chartData = useMemo(
    () =>
      (timeseriesQuery.data?.series ?? timeseriesQuery.data?.points ?? []).map((point) => ({
        value: Number(point.value.toFixed(1)),
        timestamp: point.timestamp,
        selected:
          point.timestamp ===
          (timeseriesQuery.data?.selected_series_timestamp_utc ??
            timeseriesQuery.data?.nearest_map_timestamp_utc ??
            timeseriesQuery.data?.product_timestamp_utc ??
            timeseriesQuery.data?.selected_timestamp_utc ??
            ""),
      })),
    [timeseriesQuery.data],
  );
  const highlightedTimestamp =
    timeseriesQuery.data?.selected_series_timestamp_utc ??
    timeseriesQuery.data?.nearest_map_timestamp_utc ??
    timeseriesQuery.data?.product_timestamp_utc ??
    timeseriesQuery.data?.selected_timestamp_utc ??
    effectiveSelectedTime;
  const highlightedPoint = useMemo(
    () => chartData.find((point) => point.timestamp === highlightedTimestamp) ?? null,
    [chartData, highlightedTimestamp],
  );

  const mapTitle = mapQuery.data?.title ?? "SARAH-3 SIS viewer";
  const mapSummary =
    mapQuery.data?.summary ??
    "Surface incoming shortwave radiation map with synchronized site extraction and a clean time-series companion.";

  return (
    <div className="page-stack source-page-stack">
      <SourceHero
        eyebrow="Source 4 - Radiation target"
        title={mapTitle}
        summary={mapSummary}
        stats={mapQuery.data?.stats ?? timeseriesQuery.data?.stats ?? []}
      />

      <section className="source-layout-grid">
        <div className="source-main-column">
          <div className="source-toolbar panel-dark">
            <SelectControl
              label="Site preset"
              value={site}
              onChange={(value) => {
                setSite(value);
                setUserSelectedTime("");
              }}
              options={(mapQuery.data?.site_presets ?? timeseriesQuery.data?.site_presets ?? [
                { id: "buttenwiesen", label: "Buttenwiesen" },
                { id: "minden", label: "Minden" },
                { id: "freiburg", label: "Freiburg" },
              ]).map((presetOption) => ({
                value: presetOption.id,
                label: presetOption.label,
              }))}
            />
            <SegmentedControl
              label="Map mode"
              value={regionMode}
              onChange={(value) => {
                setRegionMode(value);
                setUserSelectedTime("");
              }}
              options={[
                { value: "site", label: "Site focus" },
                { value: "germany", label: "Germany" },
                { value: "broader", label: "Broader map" },
                { value: "globe", label: "Globe" },
              ]}
            />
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
            <SelectControl
              label="Map frame"
              value={effectiveSelectedTime}
              onChange={setUserSelectedTime}
              options={(mapQuery.data?.time_options ?? []).map((option) => ({
                value: option.timestamp,
                label: formatDisplayDateTime(option.timestamp),
              }))}
            />
          </div>

          {coordinate.error ? <EmptyState title="Coordinate needs attention" body={coordinate.error} /> : null}
          {!coordinate.error && !mapQuery.data && mapQuery.isFetching ? <SourceLoadingState /> : null}
          {!coordinate.error && mapQuery.isError && !mapQuery.data ? (
            <EmptyState
              title="SARAH map unavailable"
              body={(mapQuery.error as Error).message || "The live SARAH map could not be loaded right now."}
            />
          ) : null}
          {!coordinate.error && mapQuery.data ? (
            <>
              <AvailabilityBanner availability={mapQuery.data.availability} />
              <div className="viewer-card">
                <div className="viewer-surface">
                  <div className="viewer-surface-header">
                    <div>
                      <p className="section-eyebrow">Map frame</p>
                      <h3>
                        {formatDisplayDateTime(
                          mapQuery.data.label_timestamp_utc ??
                            mapQuery.data.selected_timestamp_utc ??
                            mapQuery.data.selected_time,
                        )}
                      </h3>
                    </div>
                    {mapQuery.data.product_id ? (
                      <Link
                        href={`/products/${encodeURIComponent(mapQuery.data.product_id)}`}
                        className="detail-link"
                      >
                        <span>Product detail</span>
                      </Link>
                    ) : null}
                  </div>
                  <div className="viewer-stage-frame sarah-map-stage">
                    {mapQuery.data.map_frame_url || mapQuery.data.preview_url ? (
                      <GeoImageViewer
                        src={resolveApiAsset(mapQuery.data.map_frame_url ?? mapQuery.data.preview_url ?? "")}
                        alt={mapQuery.data.title}
                        frame={mapQuery.data}
                        resetKey={`${mapQuery.data.product_id ?? "sarah"}-${mapQuery.data.label_timestamp_utc ?? mapQuery.data.selected_timestamp_utc ?? ""}-${mapQuery.data.map_frame_url ?? mapQuery.data.preview_url ?? ""}-${coordinate.key}`}
                        stageClassName="sarah-map-stage"
                      />
                    ) : (
                      <EmptyState
                        title="Map preview unavailable"
                        body="The page stays available even if this map render path is temporarily unavailable."
                      />
                    )}
                  </div>
                  <div className="viewer-surface-footer">
                    <p>
                      {mapQuery.data.nearest_match_reason ??
                        mapQuery.data.quiet_note ??
                        "Use the map for spatial context, then read the synchronized chart for the site-scale SIS response."}
                    </p>
                  </div>
                </div>
                <LegendRow items={mapQuery.data.legend} />
              </div>
            </>
          ) : null}

          <div className="chart-card source-chart-card">
            <div className="chart-card-header">
              <div>
                <p className="section-eyebrow">Site time series</p>
                <h3>{timeseriesQuery.data?.title ?? "SARAH-3 SIS timeseries"}</h3>
              </div>
            </div>
            {!coordinate.error && timeseriesQuery.data ? (
              <>
                <div className="chart-focus-meta">
                  <span className={`chart-focus-pill${timeseriesQuery.data.match_type === "exact" ? " exact" : " nearest"}`}>
                    {timeseriesQuery.data.match_type === "exact" ? "Exact chart focus" : "Nearest chart focus"}
                  </span>
                  <span className="chart-focus-pill subtle">
                    {timeseriesQuery.data.selected_timestamp_utc
                      ? `Selected ${formatDisplayDateTime(timeseriesQuery.data.selected_timestamp_utc)}`
                      : "Selected frame pending"}
                  </span>
                  <span className="chart-focus-pill subtle">
                    {timeseriesQuery.data.selected_series_timestamp_utc
                      ? `Chart point ${formatDisplayDateTime(timeseriesQuery.data.selected_series_timestamp_utc)}`
                      : "Chart point pending"}
                  </span>
                  {timeseriesQuery.data.match_offset_minutes !== null &&
                  timeseriesQuery.data.match_offset_minutes !== undefined ? (
                    <span className="chart-focus-pill subtle">{`Offset ${timeseriesQuery.data.match_offset_minutes} min`}</span>
                  ) : null}
                </div>
                <p className="chart-focus-copy">
                  The highlighted chart point is resolved from the same site, map mode, and time window as the selected SARAH frame.
                </p>
              </>
            ) : null}
            {!coordinate.error && !timeseriesQuery.data && timeseriesQuery.isFetching ? (
              <SourceLoadingState />
            ) : !coordinate.error && timeseriesQuery.isError && !timeseriesQuery.data ? (
              <EmptyState
                title="Timeseries unavailable"
                body={(timeseriesQuery.error as Error).message || "The site extraction could not be loaded right now."}
              />
            ) : !coordinate.error && chartData.length ? (
              <div className="chart-wrap">
                <ResponsiveContainer width="100%" height={392}>
                  <AreaChart data={chartData}>
                    <defs>
                      <linearGradient id="sarahGradient" x1="0" y1="0" x2="0" y2="1">
                        <stop offset="0%" stopColor="#f3d56f" stopOpacity={0.72} />
                        <stop offset="100%" stopColor="#2e8ea9" stopOpacity={0.06} />
                      </linearGradient>
                    </defs>
                    <CartesianGrid stroke="rgba(218,236,248,0.10)" vertical={false} />
                    <XAxis
                      dataKey="timestamp"
                      minTickGap={36}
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
                    {highlightedTimestamp ? (
                      <ReferenceLine
                        x={highlightedTimestamp}
                        stroke="#f3d56f"
                        strokeDasharray="3 3"
                        label={{ value: "Selected frame", position: "top", fill: "#f3d56f", fontSize: 12 }}
                      />
                    ) : null}
                    {highlightedPoint ? (
                      <ReferenceDot
                        x={highlightedPoint.timestamp}
                        y={highlightedPoint.value}
                        r={6}
                        fill="#f3d56f"
                        stroke="#07111d"
                        strokeWidth={2}
                      />
                    ) : null}
                    <Area
                      type="monotone"
                      dataKey="value"
                      stroke="#f3d56f"
                      strokeWidth={2.5}
                      fill="url(#sarahGradient)"
                    />
                  </AreaChart>
                </ResponsiveContainer>
              </div>
            ) : !coordinate.error ? (
              <EmptyState
                title="Map-only mode"
                body="No site series was extracted for this window, so the page should be read in synchronized map mode."
              />
            ) : null}
          </div>
        </div>

        <div className="source-side-column">
          {!coordinate.error && mapQuery.data ? (
            <InterpretationPanel
              pageId="sarah"
              interpretation={mapQuery.data.interpretation}
              supportNote={mapQuery.data.support_note ?? timeseriesQuery.data?.support_note}
              quietNote={mapQuery.data.quiet_note ?? timeseriesQuery.data?.nearest_match_reason}
              legend={mapQuery.data.legend}
            />
          ) : null}
        </div>
      </section>
    </div>
  );
}
