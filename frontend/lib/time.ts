export type TimePreset =
  | "latest"
  | "today"
  | "previous_day"
  | "last_3_days"
  | "last_7_days"
  | "last_30_days"
  | "last_90_days"
  | "last_1_year"
  | "custom";

export const TIME_PRESET_OPTIONS: Array<{ value: TimePreset; label: string }> = [
  { value: "latest", label: "Latest" },
  { value: "today", label: "Today" },
  { value: "previous_day", label: "Prev day" },
  { value: "last_3_days", label: "3 days" },
  { value: "last_7_days", label: "7 days" },
  { value: "last_30_days", label: "30 days" },
  { value: "last_90_days", label: "90 days" },
  { value: "last_1_year", label: "1 year" },
  { value: "custom", label: "Custom" },
];

const DISPLAY_TIME_ZONE = "Europe/Budapest";
const DISPLAY_TIME_ZONE_LABEL = "Budapest";

const localDateTimeFormatter = new Intl.DateTimeFormat("en-GB", {
  timeZone: DISPLAY_TIME_ZONE,
  day: "2-digit",
  month: "short",
  year: "numeric",
  hour: "2-digit",
  minute: "2-digit",
  hour12: false,
});

const localDateFormatter = new Intl.DateTimeFormat("en-GB", {
  timeZone: DISPLAY_TIME_ZONE,
  day: "2-digit",
  month: "short",
  year: "numeric",
});

const localTimeFormatter = new Intl.DateTimeFormat("en-GB", {
  timeZone: DISPLAY_TIME_ZONE,
  hour: "2-digit",
  minute: "2-digit",
  hour12: false,
});

const utcDateTimeFormatter = new Intl.DateTimeFormat("en-GB", {
  timeZone: "UTC",
  day: "2-digit",
  month: "short",
  year: "numeric",
  hour: "2-digit",
  minute: "2-digit",
  hour12: false,
});

const utcDateFormatter = new Intl.DateTimeFormat("en-GB", {
  timeZone: "UTC",
  day: "2-digit",
  month: "short",
  year: "numeric",
});

const utcTimeFormatter = new Intl.DateTimeFormat("en-GB", {
  timeZone: "UTC",
  hour: "2-digit",
  minute: "2-digit",
  hour12: false,
});

function normalizeDate(value?: string | number | Date | null) {
  if (!value) return null;
  const date = value instanceof Date ? new Date(value.getTime()) : new Date(value);
  return Number.isNaN(date.getTime()) ? null : date;
}

function localAndUtcShareDate(date: Date) {
  return localDateFormatter.format(date) === utcDateFormatter.format(date);
}

export function formatLocalDateTime(value?: string | number | Date | null) {
  const date = normalizeDate(value);
  if (!date) return "No timestamp";
  return `${localDateTimeFormatter.format(date)} ${DISPLAY_TIME_ZONE_LABEL}`;
}

export function formatLocalDate(value?: string | number | Date | null) {
  const date = normalizeDate(value);
  if (!date) return "No date";
  return localDateFormatter.format(date);
}

export function formatLocalTime(
  value?: string | number | Date | null,
  options?: { showZoneLabel?: boolean },
) {
  const date = normalizeDate(value);
  if (!date) return options?.showZoneLabel ? `--:-- ${DISPLAY_TIME_ZONE_LABEL}` : "--:--";
  const formatted = localTimeFormatter.format(date);
  return options?.showZoneLabel ? `${formatted} ${DISPLAY_TIME_ZONE_LABEL}` : formatted;
}

export function formatUtcDateTime(value?: string | number | Date | null) {
  const date = normalizeDate(value);
  if (!date) return "No timestamp";
  return `${utcDateTimeFormatter.format(date)} UTC`;
}

export function formatUtcDate(value?: string | number | Date | null) {
  const date = normalizeDate(value);
  if (!date) return "No date";
  return utcDateFormatter.format(date);
}

export function formatUtcTime(value?: string | number | Date | null) {
  const date = normalizeDate(value);
  if (!date) return "--:-- UTC";
  return `${utcTimeFormatter.format(date)} UTC`;
}

export function formatDisplayDateTime(value?: string | number | Date | null) {
  const date = normalizeDate(value);
  if (!date) return "No timestamp";
  const utcReference = localAndUtcShareDate(date) ? formatUtcTime(date) : formatUtcDateTime(date);
  return `${formatLocalDateTime(date)} (${utcReference})`;
}

export function formatDisplayDate(value?: string | number | Date | null) {
  const date = normalizeDate(value);
  if (!date) return "No date";
  if (localAndUtcShareDate(date)) {
    return formatLocalDate(date);
  }
  return `${formatLocalDate(date)} (${formatUtcDate(date)} UTC)`;
}

export function formatDisplayTime(value?: string | number | Date | null) {
  const date = normalizeDate(value);
  if (!date) return `--:-- ${DISPLAY_TIME_ZONE_LABEL} (--:-- UTC)`;
  return `${formatLocalTime(date, { showZoneLabel: true })} (${formatUtcTime(date)})`;
}

export function formatFileSize(size?: number | null) {
  if (!size || size <= 0) return "Generated on demand";
  const units = ["B", "KB", "MB", "GB"];
  let value = size;
  let index = 0;
  while (value >= 1024 && index < units.length - 1) {
    value /= 1024;
    index += 1;
  }
  return `${value.toFixed(value >= 100 || index === 0 ? 0 : 1)} ${units[index]}`;
}

function isoAt(value: Date) {
  return value.toISOString();
}

function startOfUtcDay(value: Date) {
  return new Date(Date.UTC(value.getUTCFullYear(), value.getUTCMonth(), value.getUTCDate(), 0, 0, 0));
}

function endOfUtcDay(value: Date) {
  return new Date(Date.UTC(value.getUTCFullYear(), value.getUTCMonth(), value.getUTCDate(), 23, 59, 59));
}

function addUtcDays(value: Date, days: number) {
  const copy = new Date(value.getTime());
  copy.setUTCDate(copy.getUTCDate() + days);
  return copy;
}

export function dateInputToStartIso(value: string) {
  return value ? `${value}T00:00:00Z` : undefined;
}

export function dateInputToEndIso(value: string) {
  return value ? `${value}T23:59:59Z` : undefined;
}

export type ResolvedTimeWindow = {
  latest: boolean;
  date_from?: string;
  date_to?: string;
};

export function resolveTimeWindowAt(
  preset: TimePreset,
  customDateFrom?: string,
  customDateTo?: string,
  now: Date = new Date(),
): ResolvedTimeWindow {
  if (preset === "latest") {
    return { latest: true as const };
  }
  if (preset === "today") {
    return {
      latest: false as const,
      date_from: isoAt(startOfUtcDay(now)),
      date_to: isoAt(now),
    };
  }
  if (preset === "previous_day") {
    const previous = addUtcDays(now, -1);
    return {
      latest: false as const,
      date_from: isoAt(startOfUtcDay(previous)),
      date_to: isoAt(endOfUtcDay(previous)),
    };
  }
  if (preset === "last_3_days") {
    return {
      latest: false as const,
      date_from: isoAt(addUtcDays(now, -3)),
      date_to: isoAt(now),
    };
  }
  if (preset === "last_7_days") {
    return {
      latest: false as const,
      date_from: isoAt(addUtcDays(now, -7)),
      date_to: isoAt(now),
    };
  }
  if (preset === "last_30_days") {
    return {
      latest: false as const,
      date_from: isoAt(addUtcDays(now, -30)),
      date_to: isoAt(now),
    };
  }
  if (preset === "last_90_days") {
    return {
      latest: false as const,
      date_from: isoAt(addUtcDays(now, -90)),
      date_to: isoAt(now),
    };
  }
  if (preset === "last_1_year") {
    return {
      latest: false as const,
      date_from: isoAt(addUtcDays(now, -365)),
      date_to: isoAt(now),
    };
  }
  return {
    latest: false as const,
    date_from: dateInputToStartIso(customDateFrom ?? ""),
    date_to: dateInputToEndIso(customDateTo ?? ""),
  };
}

export function resolveTimeWindow(
  preset: TimePreset,
  customDateFrom?: string,
  customDateTo?: string,
): ResolvedTimeWindow {
  return resolveTimeWindowAt(preset, customDateFrom, customDateTo, new Date());
}
