"use client";

import { useMemo, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import { getJobs, requestDownload } from "@/lib/api";
import { parseCoordinateInput } from "@/lib/coordinates";
import { resolveTimeWindow, type TimePreset } from "@/lib/time";
import { EmptyState, JobCard, LoadingCard, SectionHeading } from "@/components/helios-ui";
import { CoordinateControl, SegmentedControl, SelectControl, TimeFilterControls } from "@/components/source-ui";

const SUBTYPE_OPTIONS: Record<string, Array<{ value: string; label: string }>> = {
  seviri: [
    { value: "all", label: "All views" },
    { value: "natural", label: "Natural" },
    { value: "ir", label: "IR" },
    { value: "wv", label: "WV" },
    { value: "hrv", label: "HRV" },
  ],
  cloud_mask: [
    { value: "all", label: "All cloud" },
    { value: "cloud_mask", label: "Cloud Mask" },
    { value: "cloud_type", label: "Cloud Type" },
  ],
  cloud_top: [{ value: "cth", label: "CTH" }],
  sarah3: [{ value: "sis", label: "SIS" }],
};

const SARAH_SITE_OPTIONS = [
  { value: "buttenwiesen", label: "Buttenwiesen" },
  { value: "minden", label: "Minden" },
  { value: "freiburg", label: "Freiburg" },
  { value: "augsburg", label: "Augsburg" },
  { value: "munich", label: "Munich" },
  { value: "stuttgart", label: "Stuttgart" },
  { value: "frankfurt", label: "Frankfurt" },
  { value: "cologne", label: "Cologne" },
  { value: "berlin", label: "Berlin" },
  { value: "leipzig", label: "Leipzig" },
  { value: "dresden", label: "Dresden" },
  { value: "hannover", label: "Hannover" },
  { value: "hamburg", label: "Hamburg" },
  { value: "kiel", label: "Kiel" },
  { value: "rostock", label: "Rostock" },
  { value: "nuremberg", label: "Nuremberg" },
];

export function DownloadsScreen() {
  const queryClient = useQueryClient();
  const [family, setFamily] = useState("seviri");
  const [subtype, setSubtype] = useState("all");
  const [scope, setScope] = useState("germany");
  const [siteId, setSiteId] = useState("buttenwiesen");
  const [preset, setPreset] = useState<TimePreset>("latest");
  const [dateFrom, setDateFrom] = useState("");
  const [dateTo, setDateTo] = useState("");
  const [latitude, setLatitude] = useState("");
  const [longitude, setLongitude] = useState("");
  const [requestMode, setRequestMode] = useState("metadata_plus_payload");
  const [stateFilter, setStateFilter] = useState("all");
  const [licenceFilter, setLicenceFilter] = useState("all");
  const timeWindow = resolveTimeWindow(preset, dateFrom, dateTo);
  const coordinate = parseCoordinateInput(latitude, longitude);

  const jobsQuery = useQuery({
    queryKey: ["downloads-jobs", family, stateFilter, licenceFilter, preset, dateFrom, dateTo],
    queryFn: () =>
      getJobs({
        family,
        state: stateFilter === "all" ? undefined : stateFilter,
        licence_state: licenceFilter === "all" ? undefined : licenceFilter,
        date_from: timeWindow.date_from,
        date_to: timeWindow.date_to,
      }),
    refetchInterval: 2000,
  });

  const createJobMutation = useMutation({
    mutationFn: requestDownload,
    onSuccess: async () => {
      await queryClient.invalidateQueries({ queryKey: ["downloads-jobs"] });
    },
  });

  const subtypeOptions = useMemo(() => SUBTYPE_OPTIONS[family] ?? [], [family]);

  return (
    <div className="page-stack">
      <section className="hero-panel compact">
        <div className="hero-copy">
          <p className="section-eyebrow">Downloads and provenance</p>
          <h1>Request real family- and date-aware exports without surfacing internal staging paths.</h1>
          <p>
            The download flow now behaves like a normal user-facing data product: browser-ready files, package manifests,
            metadata fallback when payloads are licence-gated, and filters that match the four-source scientific story.
          </p>
        </div>
      </section>

      <section className="panel">
        <SectionHeading
          eyebrow="Request export"
          title="Build a browser-ready package"
          description="Choose a family, subtype, scope, and date window. The backend will prepare a direct download or a packaged export, while keeping EUMETSAT auth server-side."
        />
        <div className="source-toolbar panel-dark">
          <SegmentedControl
            label="Family"
            value={family}
            onChange={(value) => {
              setFamily(value);
              setSubtype(SUBTYPE_OPTIONS[value]?.[0]?.value ?? "all");
            }}
            options={[
              { value: "seviri", label: "SEVIRI" },
              { value: "cloud_mask", label: "Cloud Mask / Type" },
              { value: "cloud_top", label: "CTH" },
              { value: "sarah3", label: "SARAH-3" },
            ]}
          />
          <SelectControl label="Subtype" value={subtype} onChange={setSubtype} options={subtypeOptions} />
          <SegmentedControl
            label="Scope"
            value={scope}
            onChange={setScope}
            options={[
              { value: "germany", label: "Germany" },
              { value: "globe", label: "Globe" },
            ]}
          />
          {family === "sarah3" ? (
            <SelectControl
              label="Site preset"
              value={siteId}
              onChange={setSiteId}
              options={SARAH_SITE_OPTIONS}
            />
          ) : null}
          <SegmentedControl
            label="Delivery"
            value={requestMode}
            onChange={setRequestMode}
            options={[
              { value: "metadata_plus_payload", label: "Metadata + payload" },
              { value: "metadata_only", label: "Metadata only" },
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
          <button
            type="button"
            className="button button-primary"
            disabled={Boolean(coordinate.error) || createJobMutation.isPending}
            onClick={() =>
              createJobMutation.mutate({
                family,
                subtypes: subtype === "all" ? [] : [subtype],
                scope,
                site_id: family === "sarah3" ? siteId : undefined,
                ...timeWindow,
                latest_only: timeWindow.latest,
                include_metadata: true,
                include_payload_if_permitted: requestMode === "metadata_plus_payload",
                package_strategy: timeWindow.latest ? "single" : "zip",
                destination: "local",
                ...coordinate.query,
              })
            }
          >
            Prepare download
          </button>
        </div>
      </section>

      <section className="panel">
        <SectionHeading
          eyebrow="Job history"
          title="Filtered export jobs"
          description="Track metadata-only fallbacks, payload-ready outputs, and packaged range exports without exposing server-side artifact internals."
        />
        <div className="source-toolbar panel-dark">
          <SegmentedControl
            label="State"
            value={stateFilter}
            onChange={setStateFilter}
            options={[
              { value: "all", label: "All" },
              { value: "queued", label: "Queued" },
              { value: "downloading", label: "Downloading" },
              { value: "stored", label: "Stored" },
              { value: "blocked", label: "Blocked" },
            ]}
          />
          <SegmentedControl
            label="Licence"
            value={licenceFilter}
            onChange={setLicenceFilter}
            options={[
              { value: "all", label: "All" },
              { value: "downloadable", label: "Payload ready" },
              { value: "metadata_only", label: "Metadata only" },
              { value: "restricted", label: "Restricted" },
            ]}
          />
        </div>
        <div className="jobs-grid">
          {jobsQuery.isLoading ? Array.from({ length: 3 }, (_, index) => <LoadingCard key={index} />) : null}
          {jobsQuery.data?.jobs.map((job) => <JobCard key={job.id} job={job} />)}
        </div>
        {!jobsQuery.isLoading && jobsQuery.data?.jobs.length === 0 ? (
          <EmptyState
            title="No matching jobs"
            body="Prepare an export with the current family, subtype, and date-range filters to see browser-ready download outputs here."
          />
        ) : null}
      </section>
    </div>
  );
}
