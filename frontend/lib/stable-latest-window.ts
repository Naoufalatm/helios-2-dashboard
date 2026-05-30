"use client";

import { useEffect, useMemo, useState } from "react";

import { resolveTimeWindowAt, type ResolvedTimeWindow, type TimePreset } from "@/lib/time";

const DEFAULT_LATEST_REFRESH_MS = 60_000;

type StableLatestWindowsOptions = {
  preset: TimePreset;
  customDateFrom?: string;
  customDateTo?: string;
  seriesPreset?: Exclude<TimePreset, "latest" | "custom">;
  refreshMs?: number;
  resetKeys?: Array<string | number | boolean | null | undefined>;
};

type StableLatestWindows = {
  latestSnapshotAt: string;
  timeWindow: ResolvedTimeWindow;
  seriesWindow: ResolvedTimeWindow;
};

export function useStableLatestWindows({
  preset,
  customDateFrom,
  customDateTo,
  seriesPreset = "last_7_days",
  refreshMs = DEFAULT_LATEST_REFRESH_MS,
  resetKeys = [],
}: StableLatestWindowsOptions): StableLatestWindows {
  const resetKey = JSON.stringify([preset, customDateFrom ?? "", customDateTo ?? "", ...resetKeys]);
  const [refreshTick, setRefreshTick] = useState(0);

  useEffect(() => {
    if (preset !== "latest") {
      return undefined;
    }
    const timerId = window.setInterval(() => {
      setRefreshTick((current) => current + 1);
    }, refreshMs);
    return () => window.clearInterval(timerId);
  }, [preset, refreshMs, resetKey]);

  const latestSnapshotAt = useMemo(() => {
    const snapshotSeed = `${refreshTick}:${resetKey}`;
    void snapshotSeed;
    return new Date().toISOString();
  }, [refreshTick, resetKey]);

  const snapshot = useMemo(() => new Date(latestSnapshotAt), [latestSnapshotAt]);
  const timeWindow = useMemo(
    () => resolveTimeWindowAt(preset, customDateFrom, customDateTo, snapshot),
    [customDateFrom, customDateTo, preset, snapshot],
  );
  const seriesWindow = useMemo(
    () =>
      preset === "latest"
        ? resolveTimeWindowAt(seriesPreset, customDateFrom, customDateTo, snapshot)
        : timeWindow,
    [customDateFrom, customDateTo, preset, seriesPreset, snapshot, timeWindow],
  );

  return { latestSnapshotAt, timeWindow, seriesWindow };
}
