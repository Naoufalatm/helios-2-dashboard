import type { GeoBBox } from "./types.ts";

const MIN_VIEW_RATIO = 0.08;
const EARTH_RADIUS_KM = 6371.0088;
export const GEO_VIEWER_CONTROL_ZOOM_FACTOR = 1.22;
export type GeoViewControlAction = "zoom_in" | "zoom_out" | "reset";
export interface GeoScaleBarModel {
  distanceKm: number;
  label: string;
  widthPx: number;
}

export function canUseInteractiveGeoViewer(input: {
  zoom_enabled?: boolean | null;
  preview_bbox?: GeoBBox | null;
  default_view_bbox?: GeoBBox | null;
  max_view_bbox?: GeoBBox | null;
} | null | undefined): input is {
  zoom_enabled: true;
  preview_bbox: GeoBBox;
  default_view_bbox: GeoBBox;
  max_view_bbox: GeoBBox;
} {
  return Boolean(
    input?.zoom_enabled &&
      input.preview_bbox &&
      input.default_view_bbox &&
      input.max_view_bbox &&
      input.preview_bbox.length === 4 &&
      input.default_view_bbox.length === 4 &&
      input.max_view_bbox.length === 4,
  );
}

export function shouldHandleWheelZoom(input: { ctrlKey?: boolean; metaKey?: boolean } | null | undefined) {
  return Boolean(input?.ctrlKey || input?.metaKey);
}

export function initialViewBBox(defaultViewBBox: GeoBBox | null | undefined, maxViewBBox: GeoBBox | null | undefined): GeoBBox | null {
  if (defaultViewBBox && defaultViewBBox.length === 4) {
    return [...defaultViewBBox] as GeoBBox;
  }
  if (maxViewBBox && maxViewBBox.length === 4) {
    return [...maxViewBBox] as GeoBBox;
  }
  return null;
}

export function applyGeoViewControlAction({
  action,
  activeViewBBox,
  defaultViewBBox,
  maxViewBBox,
}: {
  action: GeoViewControlAction;
  activeViewBBox: GeoBBox;
  defaultViewBBox: GeoBBox;
  maxViewBBox: GeoBBox;
}): GeoBBox {
  if (action === "reset") {
    return clampViewBBox([...defaultViewBBox], maxViewBBox);
  }
  return zoomViewBBox(
    activeViewBBox,
    maxViewBBox,
    action === "zoom_in" ? GEO_VIEWER_CONTROL_ZOOM_FACTOR : 1 / GEO_VIEWER_CONTROL_ZOOM_FACTOR,
    0.5,
    0.5,
  );
}

export function bboxToTransform({
  previewBBox,
  viewBBox,
  imageWidth,
  imageHeight,
  stageWidth,
  stageHeight,
}: {
  previewBBox: GeoBBox;
  viewBBox: GeoBBox;
  imageWidth: number;
  imageHeight: number;
  stageWidth: number;
  stageHeight: number;
}) {
  const [previewLonMin, previewLatMin, previewLonMax, previewLatMax] = previewBBox;
  const [viewLonMin, viewLatMin, viewLonMax, viewLatMax] = viewBBox;
  const previewLonSpan = Math.max(previewLonMax - previewLonMin, 1e-6);
  const previewLatSpan = Math.max(previewLatMax - previewLatMin, 1e-6);
  const cropX = ((viewLonMin - previewLonMin) / previewLonSpan) * imageWidth;
  const cropWidth = ((viewLonMax - viewLonMin) / previewLonSpan) * imageWidth;
  const cropY = ((previewLatMax - viewLatMax) / previewLatSpan) * imageHeight;
  const cropHeight = ((viewLatMax - viewLatMin) / previewLatSpan) * imageHeight;
  const scale = Math.max(stageWidth / Math.max(cropWidth, 1e-6), stageHeight / Math.max(cropHeight, 1e-6));
  const translateX = -(cropX * scale) - ((cropWidth * scale - stageWidth) / 2);
  const translateY = -(cropY * scale) - ((cropHeight * scale - stageHeight) / 2);
  return { scale, translateX, translateY };
}

export function horizontalBBoxDistanceKm(viewBBox: GeoBBox | null | undefined): number | null {
  if (!isValidBBox(viewBBox)) {
    return null;
  }
  const [lonMin, latMin, lonMax, latMax] = viewBBox;
  const centerLat = (latMin + latMax) / 2;
  const latitudeRadians = toRadians(centerLat);
  const longitudeDeltaRadians = toRadians(lonMax - lonMin);
  const haversineA = Math.cos(latitudeRadians) * Math.cos(latitudeRadians) * Math.sin(longitudeDeltaRadians / 2) ** 2;
  const haversineC = 2 * Math.atan2(Math.sqrt(haversineA), Math.sqrt(Math.max(1 - haversineA, 0)));
  if (!Number.isFinite(haversineC) || haversineC <= 0) {
    return null;
  }
  return EARTH_RADIUS_KM * haversineC;
}

export function computeGeoScaleBar({
  viewBBox,
  stageWidthPx,
  targetFraction = 0.24,
  minFraction = 0.2,
  maxFraction = 0.28,
}: {
  viewBBox: GeoBBox | null | undefined;
  stageWidthPx: number;
  targetFraction?: number;
  minFraction?: number;
  maxFraction?: number;
}): GeoScaleBarModel | null {
  const widthKm = horizontalBBoxDistanceKm(viewBBox);
  if (!widthKm || !Number.isFinite(stageWidthPx) || stageWidthPx <= 80) {
    return null;
  }

  const kmPerPixel = widthKm / stageWidthPx;
  if (!Number.isFinite(kmPerPixel) || kmPerPixel <= 0) {
    return null;
  }

  const targetWidthPx = stageWidthPx * targetFraction;
  const minWidthPx = stageWidthPx * minFraction;
  const maxWidthPx = stageWidthPx * maxFraction;
  const targetDistanceKm = Math.max(widthKm * targetFraction, 1);
  const candidates = scaleDistanceCandidates(targetDistanceKm);

  let bestCandidate: { distanceKm: number; widthPx: number; score: number } | null = null;
  for (const distanceKm of candidates) {
    const widthPx = distanceKm / kmPerPixel;
    if (!Number.isFinite(widthPx) || widthPx < 12 || widthPx > stageWidthPx * 0.45) {
      continue;
    }
    const inRange = widthPx >= minWidthPx && widthPx <= maxWidthPx;
    const score = Math.abs(widthPx - targetWidthPx) + (inRange ? 0 : stageWidthPx);
    if (!bestCandidate || score < bestCandidate.score) {
      bestCandidate = { distanceKm, widthPx, score };
    }
  }

  if (!bestCandidate) {
    return null;
  }

  return {
    distanceKm: bestCandidate.distanceKm,
    label: `${bestCandidate.distanceKm.toLocaleString("en-US")} km`,
    widthPx: bestCandidate.widthPx,
  };
}

export function zoomViewBBox(
  viewBBox: GeoBBox,
  maxViewBBox: GeoBBox,
  factor: number,
  focalXFraction: number,
  focalYFraction: number,
): GeoBBox {
  const [lonMin, latMin, lonMax, latMax] = viewBBox;
  const lonSpan = Math.max(lonMax - lonMin, 1e-6);
  const latSpan = Math.max(latMax - latMin, 1e-6);
  const focalLon = lonMin + lonSpan * focalXFraction;
  const focalLat = latMax - latSpan * focalYFraction;
  const [maxLonMin, maxLatMin, maxLonMax, maxLatMax] = maxViewBBox;
  const maxLonSpan = Math.max(maxLonMax - maxLonMin, 1e-6);
  const maxLatSpan = Math.max(maxLatMax - maxLatMin, 1e-6);
  const nextLonSpan = clampSpan(lonSpan / Math.max(factor, 1e-6), maxLonSpan * MIN_VIEW_RATIO, maxLonSpan);
  const nextLatSpan = clampSpan(latSpan / Math.max(factor, 1e-6), maxLatSpan * MIN_VIEW_RATIO, maxLatSpan);
  const nextLonMin = focalLon - nextLonSpan * focalXFraction;
  const nextLonMax = nextLonMin + nextLonSpan;
  const nextLatMax = focalLat + nextLatSpan * focalYFraction;
  const nextLatMin = nextLatMax - nextLatSpan;
  return clampViewBBox([nextLonMin, nextLatMin, nextLonMax, nextLatMax], maxViewBBox);
}

export function panViewBBox(
  viewBBox: GeoBBox,
  maxViewBBox: GeoBBox,
  deltaXFraction: number,
  deltaYFraction: number,
): GeoBBox {
  const [lonMin, latMin, lonMax, latMax] = viewBBox;
  const lonSpan = lonMax - lonMin;
  const latSpan = latMax - latMin;
  const nextLonMin = lonMin - deltaXFraction * lonSpan;
  const nextLonMax = lonMax - deltaXFraction * lonSpan;
  const nextLatMin = latMin + deltaYFraction * latSpan;
  const nextLatMax = latMax + deltaYFraction * latSpan;
  return clampViewBBox([nextLonMin, nextLatMin, nextLonMax, nextLatMax], maxViewBBox);
}

export function clampViewBBox(viewBBox: GeoBBox, maxViewBBox: GeoBBox): GeoBBox {
  let [viewLonMin, viewLatMin] = viewBBox;
  const [, , viewLonMax, viewLatMax] = viewBBox;
  const [maxLonMin, maxLatMin, maxLonMax, maxLatMax] = maxViewBBox;
  const lonSpan = Math.min(Math.max(viewLonMax - viewLonMin, (maxLonMax - maxLonMin) * MIN_VIEW_RATIO), maxLonMax - maxLonMin);
  const latSpan = Math.min(Math.max(viewLatMax - viewLatMin, (maxLatMax - maxLatMin) * MIN_VIEW_RATIO), maxLatMax - maxLatMin);

  if (viewLonMin < maxLonMin) {
    viewLonMin = maxLonMin;
  }
  if (viewLonMin + lonSpan > maxLonMax) {
    viewLonMin = maxLonMax - lonSpan;
  }
  if (viewLatMin < maxLatMin) {
    viewLatMin = maxLatMin;
  }
  if (viewLatMin + latSpan > maxLatMax) {
    viewLatMin = maxLatMax - latSpan;
  }

  return [
    viewLonMin,
    viewLatMin,
    viewLonMin + lonSpan,
    viewLatMin + latSpan,
  ];
}

function clampSpan(value: number, min: number, max: number) {
  return Math.min(Math.max(value, min), max);
}

function isValidBBox(bbox: GeoBBox | null | undefined): bbox is GeoBBox {
  return Boolean(
    bbox &&
      bbox.length === 4 &&
      bbox.every((value) => Number.isFinite(value)) &&
      bbox[2] > bbox[0] &&
      bbox[3] > bbox[1],
  );
}

function scaleDistanceCandidates(targetDistanceKm: number) {
  const steps = [1, 2, 5];
  const distances = new Set<number>();
  const baseExponent = Math.floor(Math.log10(Math.max(targetDistanceKm, 1)));
  for (let exponent = baseExponent - 2; exponent <= baseExponent + 2; exponent += 1) {
    for (const step of steps) {
      const distanceKm = step * (10 ** exponent);
      if (distanceKm >= 1) {
        distances.add(distanceKm);
      }
    }
  }
  return [...distances].sort((left, right) => left - right);
}

function toRadians(value: number) {
  return (value * Math.PI) / 180;
}
