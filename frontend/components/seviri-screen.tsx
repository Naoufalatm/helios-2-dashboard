"use client";

import { useState } from "react";
import { useQuery } from "@tanstack/react-query";

import { getSeviriSequence } from "@/lib/api";
import { parseCoordinateInput } from "@/lib/coordinates";
import { resolveTimeWindow, type TimePreset } from "@/lib/time";
import { SourceSequenceScreen } from "@/components/source-sequence-screen";
import { CoordinateControl, SegmentedControl, TimeFilterControls } from "@/components/source-ui";

export function SeviriScreen() {
  const [viewType, setViewType] = useState("natural");
  const [scope, setScope] = useState("germany");
  const [preset, setPreset] = useState<TimePreset>("latest");
  const [dateFrom, setDateFrom] = useState("");
  const [dateTo, setDateTo] = useState("");
  const [timeOfDay, setTimeOfDay] = useState("");
  const [latitude, setLatitude] = useState("");
  const [longitude, setLongitude] = useState("");
  const timeWindow = resolveTimeWindow(preset, dateFrom, dateTo);
  const coordinate = parseCoordinateInput(latitude, longitude);

  const sequenceQuery = useQuery({
    queryKey: ["seviri-sequence", viewType, scope, preset, dateFrom, dateTo, timeOfDay, coordinate.key],
    enabled: !coordinate.error,
    queryFn: () =>
      getSeviriSequence({
        view_type: viewType,
        scope,
        count: 10,
        ...timeWindow,
        time_of_day: timeOfDay || undefined,
        ...coordinate.query,
      }),
  });

  return (
    <SourceSequenceScreen
      key={`${viewType}-${scope}-${coordinate.key}`}
      eyebrow="Source 1 - Raw cloud evolution"
      fallbackTitle="SEVIRI viewer"
      fallbackSummary="Raw cloud evolution from MSG/SEVIRI, rebuilt as a light, premium image-first viewer for Germany and full-disc context."
      data={sequenceQuery.data}
      isLoading={sequenceQuery.isLoading}
      error={coordinate.error ?? (sequenceQuery.isError ? (sequenceQuery.error as Error).message : null)}
      controls={
        <>
          <SegmentedControl
            label="View type"
            value={viewType}
            onChange={setViewType}
            options={[
              { value: "natural", label: "Natural Colour" },
              { value: "ir", label: "IR" },
              { value: "wv", label: "WV" },
              { value: "hrv", label: "HRV" },
            ]}
          />
          <SegmentedControl
            label="Scope"
            value={scope}
            onChange={setScope}
            options={[
              { value: "germany", label: "Germany" },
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
            timeOfDay={timeOfDay}
            onTimeOfDayChange={setTimeOfDay}
          />
          <CoordinateControl
            latitude={latitude}
            longitude={longitude}
            onLatitudeChange={setLatitude}
            onLongitudeChange={setLongitude}
          />
        </>
      }
    />
  );
}
