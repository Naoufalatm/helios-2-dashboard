"use client";

import { useState } from "react";
import { useQuery } from "@tanstack/react-query";

import { getCthSequence } from "@/lib/api";
import { parseCoordinateInput } from "@/lib/coordinates";
import { resolveTimeWindow, type TimePreset } from "@/lib/time";
import { SourceSequenceScreen } from "@/components/source-sequence-screen";
import { CoordinateControl, SegmentedControl, TimeFilterControls } from "@/components/source-ui";

export function CthScreen() {
  const [scope, setScope] = useState("germany");
  const [preset, setPreset] = useState<TimePreset>("latest");
  const [dateFrom, setDateFrom] = useState("");
  const [dateTo, setDateTo] = useState("");
  const [latitude, setLatitude] = useState("");
  const [longitude, setLongitude] = useState("");
  const timeWindow = resolveTimeWindow(preset, dateFrom, dateTo);
  const coordinate = parseCoordinateInput(latitude, longitude);

  const sequenceQuery = useQuery({
    queryKey: ["cth-sequence", scope, preset, dateFrom, dateTo, coordinate.key],
    enabled: !coordinate.error,
    queryFn: () =>
      getCthSequence({
        scope,
        count: 10,
        aggregation: preset === "latest" ? "raw_frame" : "sampled",
        ...timeWindow,
        ...coordinate.query,
      }),
  });

  return (
    <SourceSequenceScreen
      key={`${scope}-${coordinate.key}`}
      eyebrow="Source 3 - Physical cloud context"
      fallbackTitle="Cloud Top Height"
      fallbackSummary="Physical cloud-state context from MSG Cloud Top Height, kept image-first and timeline-friendly for the supervisor flow."
      data={sequenceQuery.data}
      isLoading={sequenceQuery.isLoading}
      error={coordinate.error ?? (sequenceQuery.isError ? (sequenceQuery.error as Error).message : null)}
      layoutVariant="map-heavy"
      controls={
        <>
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
