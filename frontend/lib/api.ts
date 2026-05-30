import type {
  DecisionMatrixRow,
  DownloadDestination,
  DownloadJob,
  DownloadMode,
  DownloadJobList,
  FamilyOverview,
  HealthResponse,
  ProductDetail,
  SarahMapResponse,
  SarahTimeseriesResponse,
  SearchResponse,
  SourceSequenceResponse,
  WorkbenchCompareResponse,
  WorkbenchBundle,
} from "@/lib/types";

const API_BASE_URL =
  process.env.NEXT_PUBLIC_API_BASE_URL?.replace(/\/$/, "") ?? "http://localhost:8000/api/v1";
const API_ORIGIN = API_BASE_URL.replace(/\/api\/v1$/, "");

type QueryParamValue = string | number | boolean | string[] | null | undefined;
type CoordinateParams = { latitude?: number; longitude?: number };

function buildUrl(path: string, params?: Record<string, QueryParamValue>) {
  const url = new URL(`${API_BASE_URL}${path}`);
  if (params) {
    for (const [key, value] of Object.entries(params)) {
      if (value === null || value === undefined || value === "") {
        continue;
      }
      if (Array.isArray(value)) {
        value.forEach((item) => url.searchParams.append(key, item));
        continue;
      }
      url.searchParams.set(key, String(value));
    }
  }
  return url.toString();
}

async function fetchJson<T>(path: string, params?: Record<string, QueryParamValue>) {
  const response = await fetch(buildUrl(path, params), {
    headers: { Accept: "application/json" },
    next: { revalidate: 0 },
  });

  if (!response.ok) {
    throw new Error(`Request failed: ${response.status}`);
  }

  return (await response.json()) as T;
}

export function resolveApiAsset(url: string) {
  if (!url) {
    return "";
  }
  if (url.startsWith("http://") || url.startsWith("https://")) {
    return url;
  }
  return `${API_ORIGIN}${url}`;
}

export function getCollections() {
  return fetchJson<FamilyOverview[]>("/catalog/collections");
}

export function getDecisionMatrix() {
  return fetchJson<DecisionMatrixRow[]>("/strategy/decision-matrix");
}

export function searchProducts(params: {
  q?: string;
  family?: string[];
  availability?: string;
  keep_status?: string;
  roi?: string;
}) {
  return fetchJson<SearchResponse>("/catalog/search", params);
}

export function getProduct(productId: string) {
  return fetchJson<ProductDetail>(`/products/${productId}`);
}

export function getWorkbench() {
  return fetchJson<WorkbenchBundle>("/products/workbench/default");
}

export function getWorkbenchCompare(params: {
  compare_mode: string;
  scope: string;
  raw_view_type: string;
  anchor_timestamp: string;
  anchor_product_id?: string;
  site_id?: string;
  date_from?: string;
  date_to?: string;
  series_date_from?: string;
  series_date_to?: string;
} & CoordinateParams) {
  return fetchJson<WorkbenchCompareResponse>("/products/workbench/compare", params);
}

export function getWorkbenchCompareBenchmark(params: {
  compare_mode: string;
  scope: string;
  raw_view_type: string;
  anchor_timestamp: string;
  anchor_product_id?: string;
  site_id?: string;
  date_from?: string;
  date_to?: string;
  series_date_from?: string;
  series_date_to?: string;
} & CoordinateParams) {
  return fetchJson<WorkbenchCompareResponse>("/products/workbench/compare/benchmark", params);
}

export function getHealth() {
  return fetchJson<HealthResponse>("/health");
}

export function getSeviriSequence(params: {
  view_type: string;
  scope: string;
  count?: number;
  date_from?: string;
  date_to?: string;
  time_of_day?: string;
  latest?: boolean;
  end?: string;
} & CoordinateParams) {
  return fetchJson<SourceSequenceResponse>("/seviri/sequence", params);
}

export function getCloudMaskTypeSequence(params: {
  mode?: string;
  product_mode?: string;
  scope: string;
  count?: number;
  date_from?: string;
  date_to?: string;
  latest?: boolean;
  end?: string;
} & CoordinateParams) {
  return fetchJson<SourceSequenceResponse>("/cloud-mask-type/sequence", params);
}

export function getCthSequence(params: {
  scope: string;
  count?: number;
  date_from?: string;
  date_to?: string;
  latest?: boolean;
  aggregation?: string;
  end?: string;
} & CoordinateParams) {
  return fetchJson<SourceSequenceResponse>("/cth/sequence", params);
}

export function getSarahMap(params: {
  site_id?: string;
  site?: string;
  region_mode?: string;
  spatial_mode?: string;
  date_from?: string;
  date_to?: string;
  latest?: boolean;
  frame_timestamp?: string;
  time?: string;
  variable?: string;
} & CoordinateParams) {
  return fetchJson<SarahMapResponse>("/sarah/map", params);
}

export function getSarahTimeseries(params: {
  site_id?: string;
  site?: string;
  region_mode?: string;
  spatial_mode?: string;
  date_from?: string;
  date_to?: string;
  start?: string;
  end?: string;
  selected_timestamp?: string;
  frame_timestamp?: string;
  time?: string;
  latest?: boolean;
  variable?: string;
} & CoordinateParams) {
  return fetchJson<SarahTimeseriesResponse>("/sarah/timeseries", params);
}

export function getJobs(params?: {
  family?: string;
  state?: string;
  date_from?: string;
  date_to?: string;
  type?: string;
  licence_state?: string;
}) {
  return fetchJson<DownloadJobList>("/downloads/jobs", params);
}

export async function requestDownload(input: {
  product_id?: string;
  family?: string;
  subtypes?: string[];
  scope?: string;
  site_id?: string;
  date_from?: string;
  date_to?: string;
  latest_only?: boolean;
  include_metadata?: boolean;
  include_payload_if_permitted?: boolean;
  package_strategy?: "single" | "zip" | "manifest_bundle";
  mode?: DownloadMode;
  destination?: DownloadDestination;
} & CoordinateParams) {
  const response = await fetch(buildUrl("/downloads/request"), {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(input),
  });

  if (!response.ok) {
    throw new Error(`Download request failed: ${response.status}`);
  }

  return (await response.json()) as DownloadJob;
}

export async function createJob(input: {
  productId: string;
  mode: DownloadMode;
  destination: DownloadDestination;
}) {
  const response = await fetch(buildUrl("/downloads/jobs"), {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      product_id: input.productId,
      mode: input.mode,
      destination: input.destination,
    }),
  });

  if (!response.ok) {
    throw new Error(`Job creation failed: ${response.status}`);
  }

  return (await response.json()) as DownloadJob;
}
