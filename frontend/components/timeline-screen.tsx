/* eslint-disable @next/next/no-img-element */
"use client";

import { useEffect, useEffectEvent, useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { Line, LineChart, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";
import { Pause, Play, SkipBack, SkipForward } from "lucide-react";

import { getWorkbench, resolveApiAsset } from "@/lib/api";
import { FrameSummaryCards, LoadingCard, PreviewPanel, SectionHeading } from "@/components/helios-ui";
import { formatDisplayDateTime, formatLocalTime } from "@/lib/time";
import type { DataFamily } from "@/lib/types";

const FAMILY_OPTIONS: { value: DataFamily; label: string }[] = [
  { value: "seviri", label: "SEVIRI" },
  { value: "cloud_mask", label: "Cloud Mask / Type" },
  { value: "cloud_top", label: "Cloud Top / Analysis" },
  { value: "sarah3", label: "SARAH-3 context" },
];

const SPEED_OPTIONS = [
  { label: "1x", value: 1800 },
  { label: "2x", value: 1100 },
  { label: "4x", value: 700 },
];

export function TimelineScreen() {
  const [activeFamily, setActiveFamily] = useState<DataFamily>("seviri");
  const [frameIndex, setFrameIndex] = useState(7);
  const [isPlaying, setIsPlaying] = useState(false);
  const [speed, setSpeed] = useState(1100);
  const workbenchQuery = useQuery({ queryKey: ["workbench"], queryFn: getWorkbench });

  const stepForward = useEffectEvent(() => {
    if (!workbenchQuery.data) return;
    setFrameIndex((current) => (current + 1) % workbenchQuery.data.frames.length);
  });

  useEffect(() => {
    if (!isPlaying || !workbenchQuery.data) return;
    const timer = window.setInterval(() => stepForward(), speed);
    return () => window.clearInterval(timer);
  }, [isPlaying, speed, workbenchQuery.data]);

  if (workbenchQuery.isLoading || !workbenchQuery.data) {
    return <LoadingCard />;
  }

  const workbench = workbenchQuery.data;
  const frame = workbench.frames[frameIndex];
  const activeLayer = frame.families[activeFamily];
  const chartData = workbench.frames.map((item) => ({
    timestamp: item.timestamp,
    radiation: item.metrics.radiation_wm2,
  }));
  const hasRadiationSeries = chartData.some((item) => item.radiation !== null);
  const activeCaption = activeLayer.alignment_note ? `${activeLayer.summary} ${activeLayer.alignment_note}` : activeLayer.summary;

  return (
    <div className="page-stack">
      <section className="panel">
        <SectionHeading
          eyebrow="Timeline viewer"
          title={workbench.title}
          description="Frame-by-frame playback keeps the time story obvious. The current timestamp stays visible, the active layer swaps smoothly, and the context cards explain what changed."
        />
        <div className="timeline-top">
          <div className="timeline-main">
            <PreviewPanel
              title={`${FAMILY_OPTIONS.find((item) => item.value === activeFamily)?.label} | ${formatDisplayDateTime(frame.timestamp)}`}
              src={activeLayer.preview_url}
              caption={activeCaption}
              overlayStatus={activeLayer.access_status}
            />
            <FrameSummaryCards frame={frame} />
          </div>

          <aside className="timeline-sidebar">
            <div className="panel inset">
              <h3>Layer switcher</h3>
              <div className="chip-row">
                {FAMILY_OPTIONS.map((item) => (
                  <button
                    key={item.value}
                    type="button"
                    className={`chip${activeFamily === item.value ? " active" : ""}`}
                    onClick={() => setActiveFamily(item.value)}
                  >
                    {item.label}
                  </button>
                ))}
              </div>
              <div className="timeline-controls">
                <button type="button" className="icon-button" onClick={() => setFrameIndex((current) => Math.max(0, current - 1))}>
                  <SkipBack size={16} />
                </button>
                <button type="button" className="icon-button primary" onClick={() => setIsPlaying((current) => !current)}>
                  {isPlaying ? <Pause size={16} /> : <Play size={16} />}
                </button>
                <button
                  type="button"
                  className="icon-button"
                  onClick={() => setFrameIndex((current) => Math.min(workbench.frames.length - 1, current + 1))}
                >
                  <SkipForward size={16} />
                </button>
              </div>
              <div className="chip-row">
                {SPEED_OPTIONS.map((item) => (
                  <button
                    key={item.label}
                    type="button"
                    className={`chip${speed === item.value ? " active" : ""}`}
                    onClick={() => setSpeed(item.value)}
                  >
                    {item.label}
                  </button>
                ))}
              </div>
            </div>

            <div className="panel inset">
              <h3>Radiation context</h3>
              {hasRadiationSeries ? (
                <ResponsiveContainer width="100%" height={220}>
                  <LineChart data={chartData}>
                    <XAxis dataKey="timestamp" tickFormatter={(value) => formatLocalTime(String(value))} tickLine={false} axisLine={false} />
                    <YAxis tickLine={false} axisLine={false} />
                    <Tooltip labelFormatter={(value) => formatDisplayDateTime(String(value))} />
                    <Line type="monotone" dataKey="radiation" stroke="#ad7720" strokeWidth={3} dot={false} />
                  </LineChart>
                </ResponsiveContainer>
              ) : (
                <p className="section-description">
                  Live SARAH-3 products are aligned in the workbench, but in-app numerical radiation derivation is not rendered yet.
                </p>
              )}
            </div>
          </aside>
        </div>

        <div className="timeline-rail">
          {workbench.frames.map((item, index) => (
            <button
              key={item.label}
              type="button"
              className={`timeline-thumb${index === frameIndex ? " active" : ""}`}
              onClick={() => setFrameIndex(index)}
            >
              <img src={resolveApiAsset(item.families[activeFamily].preview_url)} alt={`${item.label} preview`} />
              <span>{formatLocalTime(item.timestamp, { showZoneLabel: true })}</span>
            </button>
          ))}
        </div>
      </section>
    </div>
  );
}
