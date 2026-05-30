"use client";

import { useEffect, useState } from "react";
import { motion } from "framer-motion";
import { ChevronLeft, ChevronRight, Pause, Play } from "lucide-react";

import { EmptyState } from "@/components/helios-ui";
import {
  AvailabilityBanner,
  InterpretationPanel,
  LegendRow,
  SourceHero,
  SourceLoadingState,
  ViewerSurface,
} from "@/components/source-ui";
import { formatDisplayDate, formatLocalTime, formatUtcTime } from "@/lib/time";
import type { SequenceFrame, SourceSequenceResponse } from "@/lib/types";

interface SourceSequenceScreenProps {
  eyebrow: string;
  fallbackTitle: string;
  fallbackSummary: string;
  data?: SourceSequenceResponse;
  isLoading: boolean;
  error?: string | null;
  controls: React.ReactNode;
  layoutVariant?: "default" | "map-heavy";
  analysisPlacement?: "side" | "below";
}

export function SourceSequenceScreen({
  eyebrow,
  fallbackTitle,
  fallbackSummary,
  data,
  isLoading,
  error,
  controls,
  layoutVariant = "default",
  analysisPlacement = "side",
}: SourceSequenceScreenProps) {
  const frames = data?.frames ?? [];
  const [userIndex, setUserIndex] = useState<number | null>(null);
  const [isPlaying, setIsPlaying] = useState(false);
  const activeIndex = Math.min(userIndex ?? (data?.default_frame_index ?? 0), Math.max(frames.length - 1, 0));

  useEffect(() => {
    if (!isPlaying || frames.length < 2) return;
    const interval = window.setInterval(() => {
      setUserIndex((current) => {
        const baseIndex = current ?? (data?.default_frame_index ?? 0);
        return (baseIndex + 1) % frames.length;
      });
    }, 1100);
    return () => window.clearInterval(interval);
  }, [data?.default_frame_index, frames.length, isPlaying]);

  const activeFrame: SequenceFrame | null = frames[activeIndex] ?? null;

  function step(direction: -1 | 1) {
    if (!frames.length) return;
    setUserIndex((current) => {
      const baseIndex = current ?? (data?.default_frame_index ?? 0);
      const next = baseIndex + direction;
      if (next < 0) return frames.length - 1;
      if (next >= frames.length) return 0;
      return next;
    });
  }

  return (
    <div className="page-stack source-page-stack">
      <SourceHero
        eyebrow={eyebrow}
        title={data?.title ?? fallbackTitle}
        summary={data?.summary ?? fallbackSummary}
        stats={data?.stats ?? []}
      />

      <section
        className={`source-layout-grid${layoutVariant === "map-heavy" ? " map-heavy" : ""}${
          analysisPlacement === "below" ? " full-frame" : ""
        }`}
      >
        <div className="source-main-column">
          <div className="source-toolbar panel-dark">{controls}</div>
          {isLoading ? <SourceLoadingState /> : null}
          {error ? (
            <EmptyState
              title="Live source unavailable"
              body={error || "The page could not load its live source sequence right now."}
            />
          ) : null}
          {!isLoading && !error && data ? (
            <>
              <AvailabilityBanner availability={data.availability} />
              <div
                className={`viewer-card${layoutVariant === "map-heavy" ? " map-heavy" : ""}${
                  analysisPlacement === "below" ? " full-frame" : ""
                }`}
              >
                <ViewerSurface
                  title={data.title}
                  activeFrame={activeFrame}
                  emptyTitle="No frames available"
                  emptyBody="This source page stayed available, but the backend did not return any renderable frames for the current filter path."
                />
                <LegendRow items={data.legend} />
              </div>
              <div className="timeline-card">
                <div className="timeline-topline">
                  <div>
                    <p className="section-eyebrow">Timeline Playback</p>
                    <h3>{data.cadence_label}</h3>
                  </div>
                  <div className="timeline-controls">
                    <button type="button" className="icon-button" onClick={() => step(-1)} aria-label="Previous frame">
                      <ChevronLeft size={16} />
                    </button>
                    <button
                      type="button"
                      className="icon-button primary"
                      onClick={() => setIsPlaying((current) => !current)}
                      aria-label={isPlaying ? "Pause playback" : "Play sequence"}
                    >
                      {isPlaying ? <Pause size={16} /> : <Play size={16} />}
                    </button>
                    <button type="button" className="icon-button" onClick={() => step(1)} aria-label="Next frame">
                      <ChevronRight size={16} />
                    </button>
                  </div>
                </div>
                <div className="timeline-rail">
                  {frames.map((frame, index) => {
                    const timestamp = frame.label_timestamp_utc ?? frame.frame_timestamp_utc ?? frame.timestamp;
                    return (
                    <motion.button
                      key={`${frame.product_id}-${frame.timestamp}`}
                      type="button"
                      className={`timeline-chip${index === activeIndex ? " active" : ""}`}
                      onClick={() => {
                        setUserIndex(index);
                        setIsPlaying(false);
                      }}
                      whileTap={{ scale: 0.98 }}
                    >
                      <strong>{formatLocalTime(timestamp, { showZoneLabel: true })}</strong>
                      <span>{`${formatDisplayDate(timestamp)} / ${formatUtcTime(timestamp)}`}</span>
                    </motion.button>
                    );
                  })}
                </div>
              </div>
              {analysisPlacement === "below" ? (
                <div className="analysis-panel below-flow">
                  <InterpretationPanel
                    pageId={data.page_id}
                    interpretation={data.interpretation}
                    supportNote={data.support_note}
                    quietNote={data.quiet_note}
                    activeFrame={activeFrame}
                    legend={data.legend}
                  />
                </div>
              ) : null}
            </>
          ) : null}
        </div>

        <div className="source-side-column">
          {data ? (
            analysisPlacement === "side" ? (
              <InterpretationPanel
                pageId={data.page_id}
                interpretation={data.interpretation}
                supportNote={data.support_note}
                quietNote={data.quiet_note}
                activeFrame={activeFrame}
                legend={data.legend}
              />
            ) : null
          ) : null}
        </div>
      </section>
    </div>
  );
}
