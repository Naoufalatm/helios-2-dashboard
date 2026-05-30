"use client";

import { useState } from "react";
import { useQuery } from "@tanstack/react-query";

import { getCloudMaskTypeSequence } from "@/lib/api";
import { parseCoordinateInput } from "@/lib/coordinates";
import { resolveTimeWindow, type TimePreset } from "@/lib/time";
import { SourceSequenceScreen } from "@/components/source-sequence-screen";
import { CoordinateControl, SegmentedControl, TimeFilterControls } from "@/components/source-ui";

export function CloudMaskTypeScreen() {
  const [productMode, setProductMode] = useState("mask");
  const [scope, setScope] = useState("germany");
  const [preset, setPreset] = useState<TimePreset>("latest");
  const [dateFrom, setDateFrom] = useState("");
  const [dateTo, setDateTo] = useState("");
  const [latitude, setLatitude] = useState("");
  const [longitude, setLongitude] = useState("");
  const timeWindow = resolveTimeWindow(preset, dateFrom, dateTo);
  const coordinate = parseCoordinateInput(latitude, longitude);

  const sequenceQuery = useQuery({
    queryKey: ["cloud-mask-type-sequence", productMode, scope, preset, dateFrom, dateTo, coordinate.key],
    enabled: !coordinate.error,
    queryFn: () =>
      getCloudMaskTypeSequence({
        product_mode: productMode,
        scope,
        count: 10,
        ...timeWindow,
        ...coordinate.query,
      }),
  });

  return (
    <SourceSequenceScreen
      key={`${productMode}-${scope}-${coordinate.key}`}
      eyebrow="Source 2 - Scene structure"
      fallbackTitle="Cloud Mask / Type"
      fallbackSummary="Discrete cloud-structure viewing that complements SEVIRI by turning texture into explicit scene structure."
      data={sequenceQuery.data}
      isLoading={sequenceQuery.isLoading}
      error={coordinate.error ?? (sequenceQuery.isError ? (sequenceQuery.error as Error).message : null)}
      layoutVariant="map-heavy"
      controls={
        <>
          <SegmentedControl
            label="Product mode"
            value={productMode}
            onChange={setProductMode}
            options={[
              { value: "mask", label: "Cloud Mask" },
              { value: "type", label: "Cloud Type" },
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
