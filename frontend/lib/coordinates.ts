export const GERMANY_COORDINATE_BOUNDS = {
  longitudeMin: 5.5,
  longitudeMax: 15.5,
  latitudeMin: 47.0,
  latitudeMax: 55.1,
} as const;

export const GERMANY_COORDINATE_RANGE_LABEL = "Lon 5.5 to 15.5, Lat 47.0 to 55.1";

export interface CoordinateQuery {
  latitude?: number;
  longitude?: number;
}

export interface ParsedCoordinate {
  hasCoordinate: boolean;
  latitude?: number;
  longitude?: number;
  query: CoordinateQuery;
  key: string;
  label: string | null;
  error: string | null;
}

function parseDecimal(value: string) {
  const trimmed = value.trim();
  if (!trimmed) return null;
  const parsed = Number(trimmed);
  return Number.isFinite(parsed) ? parsed : Number.NaN;
}

export function parseCoordinateInput(latitudeText: string, longitudeText: string): ParsedCoordinate {
  const latitude = parseDecimal(latitudeText);
  const longitude = parseDecimal(longitudeText);

  if (latitude === null && longitude === null) {
    return {
      hasCoordinate: false,
      query: {},
      key: "no-coordinate",
      label: null,
      error: null,
    };
  }

  if (latitude === null || longitude === null) {
    return {
      hasCoordinate: false,
      query: {},
      key: "partial-coordinate",
      label: null,
      error: "Enter latitude and longitude together.",
    };
  }

  if (!Number.isFinite(latitude) || !Number.isFinite(longitude)) {
    return {
      hasCoordinate: false,
      query: {},
      key: "invalid-coordinate",
      label: null,
      error: "Coordinates must be numeric decimal degrees.",
    };
  }

  const { latitudeMin, latitudeMax, longitudeMin, longitudeMax } = GERMANY_COORDINATE_BOUNDS;
  if (latitude < latitudeMin || latitude > latitudeMax || longitude < longitudeMin || longitude > longitudeMax) {
    return {
      hasCoordinate: false,
      query: {},
      key: `out-of-range-${latitude}-${longitude}`,
      label: null,
      error: `Coordinate must stay inside Germany range: ${GERMANY_COORDINATE_RANGE_LABEL}.`,
    };
  }

  return {
    hasCoordinate: true,
    latitude,
    longitude,
    query: { latitude, longitude },
    key: `${latitude.toFixed(4)}:${longitude.toFixed(4)}`,
    label: `${latitude.toFixed(4)}N, ${longitude.toFixed(4)}E`,
    error: null,
  };
}
