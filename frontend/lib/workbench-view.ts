import type { SelectedCoordinate, SourceSequenceResponse, ViewerLegendItem, ViewerStat } from "./types";

export type WorkbenchCompareSelection = {
  scope: string;
  anchorTimestamp?: string | null;
  anchorProductId?: string | null;
  coordinateKey?: string;
};

function selectedCoordinateKey(selectedCoordinate?: SelectedCoordinate | null) {
  if (!selectedCoordinate) {
    return "no-coordinate";
  }
  return `${selectedCoordinate.latitude.toFixed(4)}:${selectedCoordinate.longitude.toFixed(4)}`;
}

export function matchesWorkbenchRawSelection(
  response: Pick<SourceSequenceResponse, "scope" | "selected_coordinate"> | null | undefined,
  scope: string,
  coordinateKey = "no-coordinate",
) {
  return Boolean(
    response &&
      response.scope === scope &&
      selectedCoordinateKey(response.selected_coordinate) === coordinateKey,
  );
}

export function matchesWorkbenchCompareSelection(
  response:
    | {
        anchor_scope: string;
        anchor_timestamp_utc: string;
        anchor_frame: { product_id: string };
        selected_coordinate?: SelectedCoordinate | null;
      }
    | null
    | undefined,
  selection: WorkbenchCompareSelection,
) {
  if (!response || !selection.anchorTimestamp || !selection.anchorProductId) {
    return false;
  }
  return (
    response.anchor_scope === selection.scope &&
    response.anchor_timestamp_utc === selection.anchorTimestamp &&
    response.anchor_frame.product_id === selection.anchorProductId &&
    selectedCoordinateKey(response.selected_coordinate) === (selection.coordinateKey ?? "no-coordinate")
  );
}

export function predictedWorkbenchLegend(
  response:
    | {
        predicted_legend?: ViewerLegendItem[] | null;
      }
    | null
    | undefined,
) {
  return response?.predicted_legend?.length ? response.predicted_legend : [];
}

export function findWorkbenchAgreementStat(
  stats: Array<Pick<ViewerStat, "label" | "value" | "help">> | null | undefined,
) {
  if (!stats?.length) {
    return null;
  }
  return stats.find((stat) => stat.label === "Cloud share delta" || stat.label === "Median-top delta") ?? null;
}

export function buildSarahSiteDeltaStat(params: {
  predictedValue?: number | null;
  officialValue?: number | null;
}) {
  const { predictedValue, officialValue } = params;
  if (predictedValue === null || predictedValue === undefined || officialValue === null || officialValue === undefined) {
    return null;
  }
  const delta = predictedValue - officialValue;
  return {
    label: "Site SIS delta",
    value: `${delta >= 0 ? "+" : ""}${delta.toFixed(1)} W m-2`,
    help: "Generated minus official selected-site SIS. Smaller absolute values mean the generated SARAH context is closer to the official benchmark.",
  };
}
