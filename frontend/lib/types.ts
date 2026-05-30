export type DataFamily =
  | "seviri"
  | "cloud_mask"
  | "cloud_top"
  | "sarah3"
  | "amv"
  | "rgb_quicklooks"
  | "li"
  | "irs"
  | "leo_swaths"
  | "dcs"
  | "microphysics";

export type KeepStatus = "core" | "optional" | "future" | "excluded";
export type PayloadAccessStatus = "downloadable" | "metadata_only" | "restricted";
export type ModelRole =
  | "raw_input"
  | "auxiliary_target"
  | "physical_context"
  | "radiation_signal"
  | "optional_motion"
  | "qa_only";

export type DownloadMode = "metadata" | "payload";
export type DownloadDestination = "local" | "minio";
export type DownloadState = "queued" | "downloading" | "stored" | "failed" | "blocked";
export type DownloadKind = "payload" | "metadata" | "package";
export type PackageStrategy = "single" | "zip" | "manifest_bundle";

export interface InterpretationNote {
  title: string;
  body: string;
}

export interface FamilyOverview {
  id: string;
  data_family: DataFamily;
  title: string;
  plain_label: string;
  status: KeepStatus;
  role: string;
  what_it_is: string;
  why_selected: string;
  role_in_model: string;
  typical_form: string;
  model_role: ModelRole;
  interpretation_notes: InterpretationNote[];
  germany_note: string;
  preview_product_id: string;
  accent: string;
}

export interface DecisionMatrixRow {
  family: DataFamily;
  label: string;
  status: KeepStatus;
  what_it_gives: string;
  role_in_skyfusion: string;
  v1_decision: string;
  reasoning: string;
}

export interface ProductSummary {
  id: string;
  title: string;
  data_family: DataFamily;
  product_type: string;
  source_collection: string;
  sensing_time: string;
  publication_time: string;
  bbox: [number, number, number, number];
  germany_supported: boolean;
  germany_coverage_note: string;
  file_format: string;
  payload_access_status: PayloadAccessStatus;
  preview_url: string;
  download_job_endpoint: string;
  interpretation_summary: string;
  model_role: ModelRole;
  keep_status: KeepStatus;
  resolution: string;
  time_coverage: string;
  spatial_coverage: string;
  licensing_note: string;
  why_selected: string;
  why_not_others: string;
}

export interface FileEntry {
  id: string;
  label: string;
  file_name: string;
  format: string;
  size_label: string;
  size_bytes: number;
  access_status: PayloadAccessStatus;
  type: string;
  download_url?: string | null;
  metadata_url?: string | null;
  note?: string | null;
}

export interface FrameMetric {
  cloud_coverage_percent: number | null;
  mean_cloud_top_km: number | null;
  radiation_wm2: number | null;
  scene_note: string;
}

export type GeoBBox = [number, number, number, number];

export interface SelectedCoordinate {
  latitude: number;
  longitude: number;
  label: string;
}

export interface TimelineFrame {
  index: number;
  timestamp: string;
  preview_url: string;
  metrics: FrameMetric;
}

export interface ProductDetail extends ProductSummary {
  entries: FileEntry[];
  what_it_is: string;
  why_it_matters: string;
  limitations: string;
  workbench_sequence_id: string;
  tags: string[];
  overview_notes: InterpretationNote[];
  metadata: Record<string, string>;
  provenance: string[];
  timeline_frames: TimelineFrame[];
}

export interface SearchInsight {
  result_count: number;
  latest_timestamp: string | null;
  germany_ready_count: number;
  restricted_count: number;
  coverage_note: string;
}

export interface SearchResponse {
  query?: string | null;
  filters_applied: Record<string, string | string[] | null | undefined>;
  insight: SearchInsight;
  results: ProductSummary[];
}

export interface WorkbenchFrameFamily {
  product_id: string;
  preview_url: string;
  access_status: PayloadAccessStatus;
  summary: string;
  alignment_note?: string | null;
}

export interface WorkbenchFrame {
  index: number;
  timestamp: string;
  label: string;
  metrics: FrameMetric;
  families: Record<DataFamily, WorkbenchFrameFamily>;
}

export interface WorkbenchBundle {
  sequence_id: string;
  title: string;
  focus_region: string;
  germany_bbox: [number, number, number, number];
  helper_text: InterpretationNote[];
  frames: WorkbenchFrame[];
  family_spotlights: FamilyOverview[];
}

export interface IncludedProduct {
  product_id: string;
  title: string;
  family: DataFamily | string;
  source_collection?: string | null;
  sensing_time?: string | null;
  payload_access_status: PayloadAccessStatus;
  subtype?: string | null;
  licensing_note?: string | null;
}

export interface DownloadOutput {
  id: string;
  filename: string;
  content_type: string;
  size_bytes: number;
  download_kind: DownloadKind;
  licence_state: PayloadAccessStatus;
  is_browser_download_ready: boolean;
  download_url?: string | null;
}

export interface DownloadJob {
  id: string;
  product_id?: string | null;
  product_title: string;
  family: DataFamily | string;
  subtypes?: string[];
  mode?: DownloadMode | null;
  destination: DownloadDestination;
  state: DownloadState;
  progress_percent: number;
  created_at: string;
  updated_at: string;
  payload_access_status: PayloadAccessStatus;
  licence_state: PayloadAccessStatus;
  status_message: string;
  provenance: string[];
  download_url?: string | null;
  filename?: string | null;
  content_type?: string | null;
  size_bytes?: number | null;
  download_kind?: DownloadKind | null;
  is_browser_download_ready?: boolean;
  outputs?: DownloadOutput[];
  included_products?: IncludedProduct[];
  package_manifest?: Record<string, unknown> | null;
  date_from?: string | null;
  date_to?: string | null;
  scope?: string | null;
  site_id?: string | null;
  selected_coordinate?: SelectedCoordinate | null;
  destination_path?: string | null;
  local_artifact_path?: string | null;
}

export interface DownloadJobList {
  jobs: DownloadJob[];
}

export interface HealthResponse {
  app_name: string;
  mode: string;
  server_time: string;
  proxy_configured: boolean;
  preview_generation: string;
  search_status: string;
  environment_loaded: boolean;
  live_mode_configured: boolean;
  token_status: string;
  upstream_reachable: boolean;
  preview_ready: boolean;
  storage_ready: boolean;
}

export type AvailabilityState = "ready" | "limited" | "unavailable";

export interface AvailabilityNote {
  state: AvailabilityState;
  title: string;
  body: string;
}

export interface ViewerLegendItem {
  label: string;
  color: string;
  description?: string | null;
}

export interface ViewerStat {
  label: string;
  value: string;
  help?: string | null;
}

export interface SourceInterpretation {
  title: string;
  body: string;
  why_it_matters: string;
  skyfusion_story: string;
  limitations: string;
  insights: string[];
}

export interface SequenceFrame {
  index: number;
  product_id: string;
  timestamp: string;
  label: string;
  frame_timestamp_utc?: string | null;
  selected_timestamp_utc?: string | null;
  product_timestamp_utc?: string | null;
  label_timestamp_utc?: string | null;
  is_exact_match?: boolean;
  nearest_match_reason?: string | null;
  source_collection_id?: string | null;
  render_pipeline_id?: string | null;
  view_type?: string | null;
  scope?: string | null;
  field_name?: string | null;
  units?: string | null;
  render_type?: string | null;
  color_scale_name?: string | null;
  preview_url: string;
  access_status: PayloadAccessStatus;
  detail_href?: string | null;
  note?: string | null;
  metrics: FrameMetric;
  preview_bbox?: GeoBBox | null;
  default_view_bbox?: GeoBBox | null;
  max_view_bbox?: GeoBBox | null;
  zoom_enabled?: boolean | null;
  selected_coordinate?: SelectedCoordinate | null;
}

export interface SourceSequenceResponse {
  page_id: string;
  title: string;
  summary: string;
  source_name: string;
  source_mode: string;
  mode_requested?: string | null;
  mode_resolved?: string | null;
  scope: string;
  cadence_label: string;
  coverage_label: string;
  default_frame_index: number;
  timestamps?: string[];
  selected_timestamp_utc?: string | null;
  product_timestamp_utc?: string | null;
  label_timestamp_utc?: string | null;
  is_exact_match?: boolean;
  nearest_match_reason?: string | null;
  availability: AvailabilityNote;
  availability_state?: AvailabilityState | null;
  availability_reason?: string | null;
  interpretation: SourceInterpretation;
  support_note?: string | null;
  quiet_note?: string | null;
  stats: ViewerStat[];
  legend: ViewerLegendItem[];
  frames: SequenceFrame[];
  preview_bbox?: GeoBBox | null;
  default_view_bbox?: GeoBBox | null;
  max_view_bbox?: GeoBBox | null;
  zoom_enabled?: boolean | null;
  selected_coordinate?: SelectedCoordinate | null;
}

export interface SitePreset {
  id: string;
  label: string;
  latitude: number;
  longitude: number;
  summary: string;
}

export interface SarahTimeOption {
  label: string;
  timestamp: string;
}

export interface SarahMapResponse {
  page_id: string;
  title: string;
  summary: string;
  site_presets: SitePreset[];
  selected_site: string;
  region_mode?: string;
  spatial_mode: string;
  variable?: string;
  units?: string;
  available_timestamps?: string[];
  selected_time?: string | null;
  selected_timestamp_utc?: string | null;
  product_timestamp_utc?: string | null;
  label_timestamp_utc?: string | null;
  is_exact_match?: boolean;
  nearest_match_reason?: string | null;
  selected_product_id?: string | null;
  product_id?: string | null;
  preview_url?: string | null;
  map_frame_url?: string | null;
  availability: AvailabilityNote;
  interpretation: SourceInterpretation;
  support_note?: string | null;
  quiet_note?: string | null;
  stats: ViewerStat[];
  legend: ViewerLegendItem[];
  time_options: SarahTimeOption[];
  preview_bbox?: GeoBBox | null;
  default_view_bbox?: GeoBBox | null;
  max_view_bbox?: GeoBBox | null;
  zoom_enabled?: boolean | null;
  selected_coordinate?: SelectedCoordinate | null;
}

export interface SarahTimeseriesPoint {
  timestamp: string;
  value: number;
  nearest_map_timestamp_utc?: string | null;
  is_exact_match?: boolean;
}

export interface SarahTimeseriesResponse {
  page_id: string;
  title: string;
  summary: string;
  units: string;
  selected_site: string;
  site_id?: string | null;
  site_presets: SitePreset[];
  start_time: string;
  end_time: string;
  variable?: string;
  timestamps?: string[];
  nearest_map_timestamps?: string[];
  selected_timestamp_utc?: string | null;
  product_timestamp_utc?: string | null;
  label_timestamp_utc?: string | null;
  is_exact_match?: boolean;
  nearest_match_reason?: string | null;
  availability: AvailabilityNote;
  interpretation: SourceInterpretation;
  support_note?: string | null;
  stats: ViewerStat[];
  points: SarahTimeseriesPoint[];
  series?: SarahTimeseriesPoint[];
  values?: number[];
  series_values?: number[];
  series_start_utc?: string | null;
  series_end_utc?: string | null;
  available_timestamps?: string[];
  nearest_map_timestamp_utc?: string | null;
  selected_series_timestamp_utc?: string | null;
  match_type?: string | null;
  match_offset_minutes?: number | null;
  selected_coordinate?: SelectedCoordinate | null;
}

export interface WorkbenchInterpretationCard {
  eyebrow: string;
  title: string;
  body: string;
  tone?: string | null;
}

export interface WorkbenchCompareResponse {
  anchor_source: string;
  anchor_timestamp_utc: string;
  anchor_scope: string;
  anchor_region?: string | null;
  anchor_view_type: string;
  compared_source: string;
  compared_timestamp_utc?: string | null;
  official_timestamp_utc?: string | null;
  predicted_timestamp_utc?: string | null;
  resolution_mode?: string | null;
  provenance_mode?: string | null;
  match_type: string;
  match_offset_minutes?: number | null;
  source_lag_minutes?: number | null;
  benchmark_lag_minutes?: number | null;
  generation_method?: string | null;
  generation_backend?: string | null;
  generation_latency_ms?: number | null;
  official_status?: string | null;
  model_confidence?: number | null;
  model_version?: string | null;
  anchor_frame_url?: string | null;
  compared_frame_url?: string | null;
  official_frame_url?: string | null;
  predicted_frame_url?: string | null;
  anchor_frame: SequenceFrame;
  compared_frame?: SequenceFrame | null;
  official_frame?: SequenceFrame | null;
  predicted_frame?: SequenceFrame | null;
  compare_summary: string;
  interpretation_cards: WorkbenchInterpretationCard[];
  provenance_note?: string | null;
  official_provenance_note?: string | null;
  predicted_provenance_note?: string | null;
  availability: AvailabilityNote;
  legend: ViewerLegendItem[];
  predicted_legend?: ViewerLegendItem[];
  stats: ViewerStat[];
  site_presets?: SitePreset[];
  site_series?: SarahTimeseriesPoint[];
  official_site_series?: SarahTimeseriesPoint[];
  predicted_site_series?: SarahTimeseriesPoint[];
  selected_series_timestamp_utc?: string | null;
  nearest_series_timestamp_utc?: string | null;
  official_selected_series_timestamp_utc?: string | null;
  official_nearest_series_timestamp_utc?: string | null;
  predicted_selected_series_timestamp_utc?: string | null;
  predicted_nearest_series_timestamp_utc?: string | null;
  units?: string | null;
  selected_coordinate?: SelectedCoordinate | null;
}
