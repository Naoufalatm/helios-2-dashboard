/* eslint-disable @next/next/no-img-element */
"use client";

import { motion } from "framer-motion";
import Link from "next/link";
import { AlertTriangle, ArrowRight, CheckCircle2, Lock, MapPinned, ShieldCheck } from "lucide-react";
import { formatDistanceToNowStrict } from "date-fns";

import { resolveApiAsset } from "@/lib/api";
import { formatDisplayDateTime, formatFileSize } from "@/lib/time";
import type {
  DecisionMatrixRow,
  DownloadJob,
  FamilyOverview,
  PayloadAccessStatus,
  ProductSummary,
  SearchInsight,
  WorkbenchFrame,
} from "@/lib/types";

export function formatDateTime(value?: string | null) {
  return formatDisplayDateTime(value);
}

export function statusTone(status: PayloadAccessStatus) {
  if (status === "downloadable") return "tone-downloadable";
  if (status === "metadata_only") return "tone-metadata";
  return "tone-restricted";
}

export function statusLabel(status: PayloadAccessStatus) {
  if (status === "downloadable") return "Payload available";
  if (status === "metadata_only") return "Metadata available";
  return "Payload requires licence";
}

export function SectionHeading({
  eyebrow,
  title,
  description,
  actions,
}: {
  eyebrow: string;
  title: string;
  description: string;
  actions?: React.ReactNode;
}) {
  return (
    <div className="section-heading">
      <div>
        <p className="section-eyebrow">{eyebrow}</p>
        <h2>{title}</h2>
        <p className="section-description">{description}</p>
      </div>
      {actions ? <div className="section-actions">{actions}</div> : null}
    </div>
  );
}

export function MetricCard({
  label,
  value,
  caption,
}: {
  label: string;
  value: string;
  caption: string;
}) {
  return (
    <motion.article className="metric-card" whileHover={{ y: -4 }}>
      <p>{label}</p>
      <strong>{value}</strong>
      <span>{caption}</span>
    </motion.article>
  );
}

export function CoverageMap({ note }: { note: string }) {
  return (
    <div className="coverage-map">
      <div className="coverage-map-grid" />
      <div className="coverage-map-footprint" />
      <div className="coverage-map-germany" />
      <div className="coverage-map-label">
        <MapPinned size={14} />
        <span>Germany preset ROI</span>
      </div>
      <p>{note}</p>
    </div>
  );
}

export function ProductCard({ product }: { product: ProductSummary }) {
  return (
    <motion.article
      className="product-card"
      initial={{ opacity: 0, y: 10 }}
      animate={{ opacity: 1, y: 0 }}
      transition={{ duration: 0.24 }}
      whileHover={{ y: -6 }}
    >
      <div className="product-preview">
        <img src={resolveApiAsset(product.preview_url)} alt={product.title} />
        <span className={`status-pill ${statusTone(product.payload_access_status)}`}>
          {statusLabel(product.payload_access_status)}
        </span>
      </div>
      <div className="product-card-body">
        <div className="card-header-row">
          <span className="family-badge">{product.data_family.replace("_", " ")}</span>
          <span className="keep-badge">{product.keep_status}</span>
        </div>
        <h3>{product.title}</h3>
        <p>{product.interpretation_summary}</p>
        <dl className="card-meta">
          <div>
            <dt>Sensing time</dt>
            <dd>{formatDateTime(product.sensing_time)}</dd>
          </div>
          <div>
            <dt>Role</dt>
            <dd>{product.model_role.replace("_", " ")}</dd>
          </div>
          <div>
            <dt>Format</dt>
            <dd>{product.file_format}</dd>
          </div>
          <div>
            <dt>Resolution</dt>
            <dd>{product.resolution}</dd>
          </div>
        </dl>
        <div className="product-actions">
          <Link className="button button-primary" href={`/products/${product.id}`}>
            Open viewer
          </Link>
          <Link className="button button-secondary" href="/workbench">
            Compare
          </Link>
        </div>
      </div>
    </motion.article>
  );
}

export function InsightRail({ insight }: { insight: SearchInsight }) {
  return (
    <aside className="insight-rail">
      <div className="panel">
        <SectionHeading
          eyebrow="Discover insight"
          title="Germany-ready search"
          description="The curated version-1 catalog stays narrow on purpose so the interface explains the scientific choice instead of drowning users in product noise."
        />
        <div className="rail-metrics">
          <MetricCard label="Results" value={String(insight.result_count)} caption="Curated products in the current filter state" />
          <MetricCard label="Germany-ready" value={String(insight.germany_ready_count)} caption="Products that clearly cover or subset Germany" />
          <MetricCard label="Restricted" value={String(insight.restricted_count)} caption="Items that surface metadata even when payload access is gated" />
        </div>
        <CoverageMap note={insight.coverage_note} />
        <div className="status-callout">
          <ShieldCheck size={18} />
          <div>
            <strong>Fail-fast licence states</strong>
            <p>Metadata stays visible even when payload download is restricted.</p>
          </div>
        </div>
      </div>
    </aside>
  );
}

export function CollectionCard({ item }: { item: FamilyOverview }) {
  return (
    <motion.article className="collection-card" whileHover={{ y: -4 }}>
      <div className="collection-card-head">
        <span className="collection-accent" style={{ backgroundColor: item.accent }} />
        <div>
          <p className="section-eyebrow">{item.plain_label}</p>
          <h3>{item.title}</h3>
        </div>
      </div>
      <p>{item.what_it_is}</p>
      <ul className="note-list">
        <li>{item.why_selected}</li>
        <li>{item.role_in_model}</li>
        <li>{item.typical_form}</li>
      </ul>
      <Link href={`/products/${item.preview_product_id}`} className="text-link">
        Explore representative product <ArrowRight size={16} />
      </Link>
    </motion.article>
  );
}

export function DecisionTable({ rows }: { rows: DecisionMatrixRow[] }) {
  return (
    <div className="table-wrap">
      <table className="decision-table">
        <thead>
          <tr>
            <th>Family</th>
            <th>Status</th>
            <th>What it gives</th>
            <th>Role in SkyFusion</th>
            <th>Decision</th>
          </tr>
        </thead>
        <tbody>
          {rows.map((row) => (
            <tr key={row.label}>
              <td>
                <strong>{row.label}</strong>
                <p>{row.reasoning}</p>
              </td>
              <td>
                <span className={`keep-badge keep-${row.status}`}>{row.status}</span>
              </td>
              <td>{row.what_it_gives}</td>
              <td>{row.role_in_skyfusion}</td>
              <td>{row.v1_decision}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

export function PreviewPanel({
  title,
  src,
  caption,
  overlayStatus,
}: {
  title: string;
  src: string;
  caption: string;
  overlayStatus?: PayloadAccessStatus;
}) {
  return (
    <div className="preview-panel">
      <div className="preview-panel-head">
        <h3>{title}</h3>
        {overlayStatus ? (
          <span className={`status-pill ${statusTone(overlayStatus)}`}>{statusLabel(overlayStatus)}</span>
        ) : null}
      </div>
      <div className="preview-panel-frame">
        {src ? (
          <img src={resolveApiAsset(src)} alt={title} />
        ) : (
          <div className="empty-state compact">
            <h3>Preview unavailable</h3>
            <p>The live backend returned metadata without a renderable quicklook for this view.</p>
          </div>
        )}
      </div>
      <p>{caption}</p>
    </div>
  );
}

export function FrameSummaryCards({ frame }: { frame: WorkbenchFrame }) {
  return (
    <div className="summary-card-grid">
      <MetricCard
        label="Cloud coverage"
        value={
          frame.metrics.cloud_coverage_percent === null
            ? "Pending derivation"
            : `${frame.metrics.cloud_coverage_percent.toFixed(1)}%`
        }
        caption={
          frame.metrics.cloud_coverage_percent === null
            ? "Live quicklooks are aligned, but cloud-fraction derivation has not been added yet"
            : "Fraction of the Germany ROI with cloud presence"
        }
      />
      <MetricCard
        label="Mean cloud top"
        value={
          frame.metrics.mean_cloud_top_km === null
            ? "Pending derivation"
            : `${frame.metrics.mean_cloud_top_km.toFixed(1)} km`
        }
        caption={
          frame.metrics.mean_cloud_top_km === null
            ? "Physical alignment is available, but live cloud-top summary statistics are not derived in-app yet"
            : "Useful context for separating shallow and deeper systems"
        }
      />
      <MetricCard
        label="Radiation context"
        value={
          frame.metrics.radiation_wm2 === null ? "Nearest context" : `${Math.round(frame.metrics.radiation_wm2)} W/m^2`
        }
        caption={
          frame.metrics.radiation_wm2 === null
            ? "SARAH-3 is aligned as a context source; numerical in-app derivation is pending"
            : "Supervisory radiation signal aligned with the scene"
        }
      />
    </div>
  );
}

export function JobCard({ job }: { job: DownloadJob }) {
  const primaryOutput = job.outputs?.[0] ?? null;
  const readyUrl = job.download_url ?? primaryOutput?.download_url ?? null;
  const readyFilename = job.filename ?? primaryOutput?.filename ?? null;

  const icon =
    job.state === "stored" ? (
      <CheckCircle2 size={18} />
    ) : job.state === "blocked" ? (
      <Lock size={18} />
    ) : job.state === "downloading" ? (
      <ShieldCheck size={18} />
    ) : (
      <AlertTriangle size={18} />
    );

  return (
    <motion.article className="job-card" whileHover={{ y: -4 }}>
      <div className="job-card-head">
        <div className="job-icon">{icon}</div>
        <div>
          <p className="section-eyebrow">{job.family.replace("_", " ")}</p>
          <h3>{job.product_title}</h3>
        </div>
        <span className={`status-pill state-${job.state}`}>{job.state}</span>
      </div>
      <div className="job-progress">
        <div className="job-progress-bar" style={{ width: `${job.progress_percent}%` }} />
      </div>
      <div className="job-meta">
        <p>{job.status_message}</p>
        {readyFilename ? <p>Ready file: {readyFilename}</p> : null}
        {job.size_bytes ? <p>Size: {formatFileSize(job.size_bytes)}</p> : null}
        {job.download_kind ? <p>Output: {job.download_kind.replace("_", " ")}</p> : null}
        <p>Updated {formatDistanceToNowStrict(new Date(job.updated_at), { addSuffix: true })}</p>
      </div>
      {readyUrl ? (
        <a className="button button-secondary" href={resolveApiAsset(readyUrl)} download>
          Download export
        </a>
      ) : null}
    </motion.article>
  );
}

export function EmptyState({
  title,
  body,
  action,
}: {
  title: string;
  body: string;
  action?: React.ReactNode;
}) {
  return (
    <div className="empty-state">
      <h3>{title}</h3>
      <p>{body}</p>
      {action}
    </div>
  );
}

export function LoadingCard() {
  return <div className="loading-card shimmer" />;
}
