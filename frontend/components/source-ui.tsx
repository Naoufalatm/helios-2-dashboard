"use client";

import { useEffect, useId, useLayoutEffect, useMemo, useRef, useState } from "react";
import { createPortal } from "react-dom";
import { AnimatePresence, motion } from "framer-motion";
import Link from "next/link";
import { AlertTriangle, Check, ChevronDown, ExternalLink, Info, Sparkles } from "lucide-react";

import { resolveApiAsset } from "@/lib/api";
import { GeoImageViewer } from "@/components/geo-image-viewer";
import { EmptyState, LoadingCard, statusLabel, statusTone } from "@/components/helios-ui";
import { GERMANY_COORDINATE_RANGE_LABEL, parseCoordinateInput } from "@/lib/coordinates";
import { TIME_PRESET_OPTIONS, formatDisplayDateTime, type TimePreset } from "@/lib/time";
import type {
  AvailabilityNote,
  SequenceFrame,
  SourceInterpretation,
  ViewerLegendItem,
  ViewerStat,
} from "@/lib/types";

export interface FilterOption {
  value: string;
  label: string;
}

export interface TimeFilterProps {
  preset: TimePreset;
  onPresetChange: (value: TimePreset) => void;
  dateFrom: string;
  dateTo: string;
  onDateFromChange: (value: string) => void;
  onDateToChange: (value: string) => void;
  timeOfDay?: string;
  onTimeOfDayChange?: (value: string) => void;
  timeLabel?: string;
}

export interface CoordinateControlProps {
  latitude: string;
  longitude: string;
  onLatitudeChange: (value: string) => void;
  onLongitudeChange: (value: string) => void;
}

interface InterpretationMiniCard {
  eyebrow: string;
  title: string;
  body: string;
  swatch?: string;
}

function interpretationCardsForContext(
  pageId: string,
  interpretation: SourceInterpretation,
  activeFrame?: SequenceFrame | null,
  legend: ViewerLegendItem[] = [],
): InterpretationMiniCard[] {
  const viewType = activeFrame?.view_type ?? "";
  const leadColor = legend[0]?.color;

  if (pageId === "seviri" && viewType === "ir") {
    return [
      { eyebrow: "How to read", title: "Cold means higher", body: "Brighter colder structures usually point to higher cloud tops.", swatch: leadColor },
      { eyebrow: "Day/night", title: "Always useful", body: "IR remains physically readable after dark, unlike visible-only views." },
      { eyebrow: "Forecast role", title: "Deep cloud signal", body: "Cold high cloud is a strong cue for changing radiation impact." },
    ];
  }
  if (pageId === "seviri" && viewType === "wv") {
    return [
      { eyebrow: "How to read", title: "Moisture flow", body: "WV highlights upper-level moisture plumes and larger flow patterns.", swatch: leadColor },
      { eyebrow: "Day/night", title: "Round-the-clock", body: "Water-vapour structure stays meaningful both day and night." },
      { eyebrow: "Forecast role", title: "Upstream context", body: "It helps explain the broader moisture environment around Germany." },
    ];
  }
  if (pageId === "seviri" && viewType === "hrv") {
    return [
      { eyebrow: "How to read", title: "Texture and edges", body: "HRV sharpens cloud edges and fine daytime detail.", swatch: leadColor },
      { eyebrow: "Daylight", title: "Visible-only", body: "This view is strongest in daylight and quieter after dark." },
      { eyebrow: "Forecast role", title: "Local detail", body: "Small changes in cloud-edge structure become easier to notice." },
    ];
  }
  if (pageId === "seviri") {
    return [
      { eyebrow: "How to read", title: "Human-readable scene", body: "Natural Colour is the easiest quick scene read for a supervisor-facing workflow.", swatch: leadColor },
      { eyebrow: "Daylight", title: "Sunlit overview", body: "It is strongest in daylight and pairs well with IR or WV after dark." },
      { eyebrow: "Forecast role", title: "Entry view", body: "Use it first, then switch to IR or WV for more physical context." },
    ];
  }
  if (pageId === "cloud-mask-type" && interpretation.title === "Cloud Type architecture") {
    return [
      { eyebrow: "How to read", title: "Classes, not photos", body: "Cloud Type separates broad regimes rather than mimicking visible texture.", swatch: leadColor },
      { eyebrow: "Scene meaning", title: "Regime view", body: "Low, mixed, and deeper cloud regimes become easier to compare." },
      { eyebrow: "Forecast role", title: "Interpretive prior", body: "It complements Cloud Mask by adding regime-level scene context." },
    ];
  }
  if (pageId === "cloud-mask-type") {
    return [
      { eyebrow: "How to read", title: "Categorical layer", body: "Cloud Mask should read like classes rather than a photograph.", swatch: leadColor },
      { eyebrow: "Scene meaning", title: "Cloud vs clearer", body: "Use it to separate clear and cloud-detected areas quickly." },
      { eyebrow: "Forecast role", title: "Structure support", body: "It turns texture into a cleaner scene prior for interpretation and training." },
    ];
  }
  if (pageId === "cth") {
    return [
      { eyebrow: "How to read", title: "Low to high tops", body: "Lower values indicate lower cloud tops, while higher values suggest deeper systems.", swatch: leadColor },
      { eyebrow: "Physics", title: "Top height only", body: "CTH is the highest retrieved cloud top, not a full vertical profile." },
      { eyebrow: "Forecast role", title: "Physical context", body: "It helps separate shallow scenes from deeper cloud systems." },
    ];
  }
  if (pageId === "sarah") {
    return [
      { eyebrow: "How to read", title: "Map plus series", body: "The map shows the SIS field while the chart shows the selected site over time.", swatch: leadColor },
      { eyebrow: "Radiation signal", title: "Higher vs lower SIS", body: "Higher values mean stronger incoming shortwave radiation at the surface." },
      { eyebrow: "Forecast role", title: "Benchmark view", body: "SARAH is the radiation-side benchmark in the EUMETSAT-only stack." },
    ];
  }
  return [];
}

export function SegmentedControl({
  label,
  value,
  onChange,
  options,
}: {
  label: string;
  value: string;
  onChange: (value: string) => void;
  options: FilterOption[];
}) {
  return (
    <div className="segment-group">
      <p>{label}</p>
      <div className="segment-control" role="tablist" aria-label={label}>
        {options.map((option) => (
          <button
            key={option.value}
            type="button"
            className={`segment-button${value === option.value ? " active" : ""}`}
            onClick={() => onChange(option.value)}
          >
            {option.label}
          </button>
        ))}
      </div>
    </div>
  );
}

export function SelectControl({
  label,
  value,
  onChange,
  options,
}: {
  label: string;
  value: string;
  onChange: (value: string) => void;
  options: FilterOption[];
}) {
  const [isOpen, setIsOpen] = useState(false);
  const [activeIndex, setActiveIndex] = useState(0);
  const [popoverStyle, setPopoverStyle] = useState<{
    top: number;
    left: number;
    width: number;
    maxHeight: number;
  } | null>(null);
  const rootRef = useRef<HTMLDivElement | null>(null);
  const buttonRef = useRef<HTMLButtonElement | null>(null);
  const popoverRef = useRef<HTMLDivElement | null>(null);
  const optionRefs = useRef<Array<HTMLButtonElement | null>>([]);
  const listboxId = useId();
  const selectedOption = useMemo(
    () => options.find((option) => option.value === value) ?? options[0],
    [options, value],
  );
  const selectedIndex = useMemo(
    () => Math.max(0, options.findIndex((option) => option.value === value)),
    [options, value],
  );
  const canPortal = typeof document !== "undefined";

  function closeMenu({ restoreFocus = false }: { restoreFocus?: boolean } = {}) {
    setIsOpen(false);
    if (restoreFocus) {
      window.requestAnimationFrame(() => buttonRef.current?.focus());
    }
  }

  function openMenu(preferredIndex?: number) {
    const nextIndex = Math.min(
      Math.max(preferredIndex ?? selectedIndex, 0),
      Math.max(options.length - 1, 0),
    );
    setActiveIndex(nextIndex);
    setIsOpen(true);
  }

  function commitOption(index: number) {
    const option = options[index];
    if (!option) return;
    onChange(option.value);
    closeMenu({ restoreFocus: true });
  }

  useEffect(() => {
    if (!isOpen) return;

    function handlePointer(event: PointerEvent) {
      const target = event.target as Node;
      if (!rootRef.current?.contains(target) && !popoverRef.current?.contains(target)) {
        setIsOpen(false);
      }
    }

    function handleKey(event: KeyboardEvent) {
      if (event.key === "Escape") {
        setIsOpen(false);
        window.requestAnimationFrame(() => buttonRef.current?.focus());
      }
    }

    window.addEventListener("pointerdown", handlePointer, true);
    window.addEventListener("keydown", handleKey);
    return () => {
      window.removeEventListener("pointerdown", handlePointer, true);
      window.removeEventListener("keydown", handleKey);
    };
  }, [isOpen]);

  useLayoutEffect(() => {
    if (!isOpen || !buttonRef.current || !canPortal) return;

    function updatePopoverPosition() {
      if (!buttonRef.current) return;

      const rect = buttonRef.current.getBoundingClientRect();
      const estimatedHeight = Math.min(Math.max(options.length, 1) * 46 + 18, 320);
      const roomBelow = window.innerHeight - rect.bottom - 16;
      const roomAbove = rect.top - 16;
      const openUpward = roomBelow < Math.min(estimatedHeight, 220) && roomAbove > roomBelow;
      const maxHeight = Math.max(148, Math.min(openUpward ? roomAbove - 8 : roomBelow - 8, 320));
      const measuredHeight = Math.min(popoverRef.current?.offsetHeight ?? estimatedHeight, maxHeight);
      const top = openUpward ? Math.max(12, rect.top - measuredHeight - 8) : rect.bottom + 8;
      const left = Math.max(12, Math.min(rect.left, window.innerWidth - rect.width - 12));
      const width = Math.min(Math.max(rect.width, 224), window.innerWidth - left - 12);

      setPopoverStyle({
        top,
        left,
        width,
        maxHeight,
      });
    }

    updatePopoverPosition();
    window.addEventListener("resize", updatePopoverPosition);
    window.addEventListener("scroll", updatePopoverPosition, true);
    return () => {
      window.removeEventListener("resize", updatePopoverPosition);
      window.removeEventListener("scroll", updatePopoverPosition, true);
    };
  }, [canPortal, isOpen, options.length]);

  useEffect(() => {
    if (!isOpen) return;
    const target = optionRefs.current[activeIndex];
    if (!target) return;
    target.focus();
    target.scrollIntoView({ block: "nearest" });
  }, [activeIndex, isOpen]);

  return (
    <div className="segment-group" ref={rootRef}>
      <p>{label}</p>
      <div className={`timeline-select-wrap custom-select${isOpen ? " open" : ""}`}>
        <button
          ref={buttonRef}
          type="button"
          className="timeline-select-button"
          aria-haspopup="listbox"
          aria-expanded={isOpen}
          aria-controls={listboxId}
          disabled={!options.length}
          onClick={() => {
            if (isOpen) {
              closeMenu();
              return;
            }
            openMenu();
          }}
          onKeyDown={(event) => {
            if (!options.length) return;
            if (event.key === "ArrowDown") {
              event.preventDefault();
              openMenu(selectedIndex);
            }
            if (event.key === "ArrowUp") {
              event.preventDefault();
              openMenu(Math.max(selectedIndex - 1, 0));
            }
            if ((event.key === "Enter" || event.key === " ") && !isOpen) {
              event.preventDefault();
              openMenu();
            }
          }}
        >
          <span className="timeline-select-value">{selectedOption?.label ?? "Select"}</span>
          <ChevronDown size={16} className="timeline-select-icon" />
        </button>
      </div>
      {canPortal
        ? createPortal(
            <AnimatePresence>
              {isOpen && popoverStyle ? (
                <div className="timeline-select-portal">
                  <motion.div
                    ref={popoverRef}
                    id={listboxId}
                    role="listbox"
                    aria-label={label}
                    className="timeline-select-popover"
                    style={popoverStyle}
                    initial={{ opacity: 0, y: 8, scale: 0.98 }}
                    animate={{ opacity: 1, y: 0, scale: 1 }}
                    exit={{ opacity: 0, y: 6, scale: 0.98 }}
                    transition={{ duration: 0.16, ease: "easeOut" }}
                  >
                    {options.map((option, index) => {
                      const isActive = option.value === value;
                      return (
                        <button
                          key={option.value}
                          ref={(element) => {
                            optionRefs.current[index] = element;
                          }}
                          type="button"
                          role="option"
                          aria-selected={isActive}
                          tabIndex={activeIndex === index ? 0 : -1}
                          className={`timeline-select-option${isActive ? " active" : ""}`}
                          onMouseEnter={() => setActiveIndex(index)}
                          onFocus={() => setActiveIndex(index)}
                          onClick={() => commitOption(index)}
                          onKeyDown={(event) => {
                            if (event.key === "ArrowDown") {
                              event.preventDefault();
                              setActiveIndex((current) => Math.min(current + 1, options.length - 1));
                            }
                            if (event.key === "ArrowUp") {
                              event.preventDefault();
                              setActiveIndex((current) => Math.max(current - 1, 0));
                            }
                            if (event.key === "Home") {
                              event.preventDefault();
                              setActiveIndex(0);
                            }
                            if (event.key === "End") {
                              event.preventDefault();
                              setActiveIndex(Math.max(options.length - 1, 0));
                            }
                            if (event.key === "Escape") {
                              event.preventDefault();
                              closeMenu({ restoreFocus: true });
                            }
                          }}
                        >
                          <span>{option.label}</span>
                          {isActive ? <Check size={15} /> : null}
                        </button>
                      );
                    })}
                  </motion.div>
                </div>
              ) : null}
            </AnimatePresence>,
            document.body,
          )
        : null}
    </div>
  );
}

export function TimeFilterControls({
  preset,
  onPresetChange,
  dateFrom,
  dateTo,
  onDateFromChange,
  onDateToChange,
  timeOfDay,
  onTimeOfDayChange,
  timeLabel = "Time of day",
}: TimeFilterProps) {
  return (
    <div className="time-filter-card">
      <SelectControl
        label="Window"
        value={preset}
        onChange={(value) => onPresetChange(value as TimePreset)}
        options={TIME_PRESET_OPTIONS}
      />
      <details className="time-advanced" open={preset === "custom"}>
        <summary>Advanced time</summary>
        <div className="time-input-row">
          <label className="time-input">
            <span>Date from</span>
            <input type="date" value={dateFrom} onChange={(event) => onDateFromChange(event.target.value)} />
          </label>
          <label className="time-input">
            <span>Date to</span>
            <input type="date" value={dateTo} onChange={(event) => onDateToChange(event.target.value)} />
          </label>
          {onTimeOfDayChange ? (
            <label className="time-input">
              <span>{timeLabel}</span>
              <input type="time" value={timeOfDay ?? ""} onChange={(event) => onTimeOfDayChange(event.target.value)} />
            </label>
          ) : null}
        </div>
      </details>
    </div>
  );
}

export function CoordinateControl({
  latitude,
  longitude,
  onLatitudeChange,
  onLongitudeChange,
}: CoordinateControlProps) {
  const parsed = parseCoordinateInput(latitude, longitude);

  return (
    <div className={`coordinate-card${parsed.error ? " has-error" : ""}`}>
      <p>Coordinate</p>
      <div className="coordinate-input-row">
        <label className="coordinate-input">
          <span>Lat</span>
          <input
            type="number"
            inputMode="decimal"
            min="47"
            max="55.1"
            step="0.0001"
            value={latitude}
            onChange={(event) => onLatitudeChange(event.target.value)}
            placeholder="52.5200"
            aria-invalid={Boolean(parsed.error)}
          />
        </label>
        <label className="coordinate-input">
          <span>Lon</span>
          <input
            type="number"
            inputMode="decimal"
            min="5.5"
            max="15.5"
            step="0.0001"
            value={longitude}
            onChange={(event) => onLongitudeChange(event.target.value)}
            placeholder="13.4050"
            aria-invalid={Boolean(parsed.error)}
          />
        </label>
      </div>
      <span className="coordinate-hint">{parsed.error ?? parsed.label ?? GERMANY_COORDINATE_RANGE_LABEL}</span>
    </div>
  );
}

export function SourceHero({
  eyebrow,
  title,
  summary,
  stats,
}: {
  eyebrow: string;
  title: string;
  summary: string;
  stats: ViewerStat[];
}) {
  return (
    <section className="source-hero">
      <div className="source-hero-copy">
        <p className="section-eyebrow">{eyebrow}</p>
        <h1>{title}</h1>
        <p>{summary}</p>
      </div>
      <div className="source-stat-grid">
        {stats.map((stat) => (
          <article key={stat.label} className="source-stat-card">
            <span>{stat.label}</span>
            <strong>{stat.value}</strong>
            {stat.help ? <p>{stat.help}</p> : null}
          </article>
        ))}
      </div>
    </section>
  );
}

export function AvailabilityBanner({ availability }: { availability: AvailabilityNote }) {
  return (
    <div className={`availability-banner state-${availability.state}`}>
      {availability.state === "unavailable" ? <AlertTriangle size={18} /> : <Info size={18} />}
      <div>
        <strong>{availability.title}</strong>
        <p>{availability.body}</p>
      </div>
    </div>
  );
}

export function LegendRow({ items }: { items: ViewerLegendItem[] }) {
  if (!items.length) return null;
  return (
    <div className="legend-row">
      {items.map((item) => (
        <div key={item.label} className="legend-chip">
          <span style={{ background: item.color }} />
          <div>
            <strong>{item.label}</strong>
            {item.description ? <p>{item.description}</p> : null}
          </div>
        </div>
      ))}
    </div>
  );
}

export function InterpretationPanel({
  pageId,
  interpretation,
  supportNote,
  quietNote,
  activeFrame,
  legend = [],
}: {
  pageId: string;
  interpretation: SourceInterpretation;
  supportNote?: string | null;
  quietNote?: string | null;
  activeFrame?: SequenceFrame | null;
  legend?: ViewerLegendItem[];
}) {
  const miniCards = interpretationCardsForContext(pageId, interpretation, activeFrame, legend);
  return (
    <aside className="analysis-panel">
      {miniCards.length ? (
        <div className="interpretation-grid">
          {miniCards.map((card) => (
            <div key={`${card.eyebrow}-${card.title}`} className="interpretation-mini-card">
              <p>{card.eyebrow}</p>
              <strong>
                {card.swatch ? <span className="interpretation-swatch" style={{ background: card.swatch }} /> : null}
                {card.title}
              </strong>
              <span>{card.body}</span>
            </div>
          ))}
        </div>
      ) : null}
      <div className="analysis-block">
        <p className="section-eyebrow">What Am I Seeing?</p>
        <h2>{interpretation.title}</h2>
        <p>{interpretation.body}</p>
      </div>
      <div className="analysis-block">
        <p className="section-eyebrow">Why It Matters</p>
        <p>{interpretation.why_it_matters}</p>
      </div>
      <div className="analysis-block">
        <p className="section-eyebrow">SkyFusion Role</p>
        <p>{interpretation.skyfusion_story}</p>
      </div>
      <div className="analysis-highlight-list">
        {interpretation.insights.map((insight) => (
          <div key={insight} className="analysis-highlight">
            <Sparkles size={14} />
            <span>{insight}</span>
          </div>
        ))}
      </div>
      <div className="analysis-note">
        <strong>Known limitation</strong>
        <p>{interpretation.limitations}</p>
      </div>
      {supportNote ? (
        <div className="analysis-note tone-support">
          <strong>Live source note</strong>
          <p>{supportNote}</p>
        </div>
      ) : null}
      {quietNote ? (
        <div className="analysis-note tone-quiet">
          <strong>Quiet note</strong>
          <p>{quietNote}</p>
        </div>
      ) : null}
      {activeFrame?.detail_href ? (
        <Link href={activeFrame.detail_href} className="detail-link">
          <span>Open normalized product detail</span>
          <ExternalLink size={15} />
        </Link>
      ) : null}
    </aside>
  );
}

export function ViewerSurface({
  title,
  activeFrame,
  emptyTitle,
  emptyBody,
}: {
  title: string;
  activeFrame?: SequenceFrame | null;
  emptyTitle: string;
  emptyBody: string;
}) {
  const isCleanGlobeLayer =
    activeFrame?.scope === "globe" &&
    ["cloud-mask-discrete-live", "cloud-type-mtg-quicklook"].includes(activeFrame?.render_pipeline_id ?? "");

  return (
    <div className="viewer-surface">
      <div className="viewer-surface-header">
        <div>
          <p className="section-eyebrow">Active frame</p>
          <h3>
            {activeFrame
              ? formatDisplayDateTime(
                  activeFrame.label_timestamp_utc ?? activeFrame.frame_timestamp_utc ?? activeFrame.timestamp,
                )
              : "Waiting for frame"}
          </h3>
        </div>
        {activeFrame ? (
          <span className={`status-pill ${statusTone(activeFrame.access_status)}`}>{statusLabel(activeFrame.access_status)}</span>
        ) : null}
      </div>
      <div
        className={`viewer-stage-frame${isCleanGlobeLayer ? " stage-clean-globe" : ""}`}
      >
        {activeFrame ? (
          <motion.div
            key={`${activeFrame.product_id}-${activeFrame.timestamp}-${activeFrame.preview_url}`}
            initial={{ opacity: 0, scale: 1.02, y: 6 }}
            animate={{ opacity: 1, scale: 1, y: 0 }}
            transition={{ duration: 0.22, ease: "easeOut" }}
            className="viewer-image-shell"
          >
            <GeoImageViewer
              src={resolveApiAsset(activeFrame.preview_url)}
              alt={title}
              frame={activeFrame}
              resetKey={`${activeFrame.product_id}-${activeFrame.timestamp}-${activeFrame.preview_url}`}
              stageClassName={isCleanGlobeLayer ? "stage-clean-globe" : undefined}
              imageClassName={isCleanGlobeLayer ? "viewer-image-clean-globe" : undefined}
            />
          </motion.div>
        ) : (
          <EmptyState title={emptyTitle} body={emptyBody} />
        )}
      </div>
      <div className="viewer-surface-footer">
        <p>
          {activeFrame?.nearest_match_reason ??
            activeFrame?.note ??
            activeFrame?.metrics.scene_note ??
            "Step the timeline to inspect the live sequence."}
        </p>
      </div>
    </div>
  );
}

export function SourceLoadingState() {
  return (
    <div className="source-loading-grid">
      <LoadingCard />
      <LoadingCard />
      <LoadingCard />
    </div>
  );
}
