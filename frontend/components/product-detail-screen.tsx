"use client";

import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Area, AreaChart, CartesianGrid, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";

import { createJob, getProduct } from "@/lib/api";
import { formatDisplayDateTime, formatLocalTime } from "@/lib/time";
import {
  EmptyState,
  LoadingCard,
  PreviewPanel,
  SectionHeading,
  formatDateTime,
  statusLabel,
  statusTone,
} from "@/components/helios-ui";

const TABS = ["preview", "metadata", "files", "downloads", "provenance"] as const;

export function ProductDetailScreen({ productId }: { productId: string }) {
  const [tab, setTab] = useState<(typeof TABS)[number]>("preview");
  const queryClient = useQueryClient();
  const productQuery = useQuery({
    queryKey: ["product", productId],
    queryFn: () => getProduct(productId),
  });
  const createJobMutation = useMutation({
    mutationFn: createJob,
    onSuccess: async () => {
      await queryClient.invalidateQueries({ queryKey: ["downloads-jobs"] });
    },
  });

  if (productQuery.isLoading) {
    return (
      <div className="page-stack">
        <LoadingCard />
      </div>
    );
  }

  if (!productQuery.data) {
    return (
      <div className="page-stack">
        <EmptyState title="Product unavailable" body="This product could not be loaded from the backend." />
      </div>
    );
  }

  const product = productQuery.data;
  const chartData = product.timeline_frames.map((frame) => ({
    timestamp: frame.timestamp,
    radiation: frame.metrics.radiation_wm2,
  }));
  const hasRadiationSeries = chartData.some((frame) => frame.radiation !== null);

  return (
    <div className="page-stack">
      <section className="detail-hero">
        <div className="detail-hero-main">
          <p className="section-eyebrow">{product.product_type}</p>
          <h1>{product.title}</h1>
          <p>{product.what_it_is}</p>
          <div className="hero-pill-row">
            <span className={`status-pill ${statusTone(product.payload_access_status)}`}>
              {statusLabel(product.payload_access_status)}
            </span>
            <span className="family-badge">{product.data_family.replace("_", " ")}</span>
            <span className="keep-badge">{product.keep_status}</span>
          </div>
          <dl className="detail-meta-grid">
            <div>
              <dt>Sensing time</dt>
              <dd>{formatDateTime(product.sensing_time)}</dd>
            </div>
            <div>
              <dt>Publication time</dt>
              <dd>{formatDateTime(product.publication_time)}</dd>
            </div>
            <div>
              <dt>Collection</dt>
              <dd>{product.source_collection}</dd>
            </div>
            <div>
              <dt>Role in model</dt>
              <dd>{product.model_role.replace("_", " ")}</dd>
            </div>
          </dl>
        </div>
        <PreviewPanel
          title="Representative quicklook"
          src={product.preview_url}
          caption={product.germany_coverage_note}
          overlayStatus={product.payload_access_status}
        />
      </section>

      <section className="panel">
        <SectionHeading
          eyebrow="Interpretation"
          title="What this product means in the workbench"
          description={product.why_it_matters}
        />
        <div className="note-grid">
          {product.overview_notes.map((note) => (
            <article key={note.title} className="note-card">
              <h3>{note.title}</h3>
              <p>{note.body}</p>
            </article>
          ))}
        </div>
      </section>

      <section className="panel">
        <div className="tabs-row">
          {TABS.map((item) => (
            <button
              key={item}
              type="button"
              className={`chip${tab === item ? " active" : ""}`}
              onClick={() => setTab(item)}
            >
              {item}
            </button>
          ))}
        </div>

        {tab === "preview" ? (
          <div className="detail-tab-grid">
            <PreviewPanel
              title="Timeline-aligned preview"
              src={product.timeline_frames.at(-1)?.preview_url ?? product.preview_url}
              caption={product.interpretation_summary}
            />
            <div className="chart-card">
              <h3>SARAH-style context preview</h3>
              <p>The chart keeps a forecasting lens on the sequence, even when this product is not itself SARAH-3.</p>
              {hasRadiationSeries ? (
                <ResponsiveContainer width="100%" height={220}>
                  <AreaChart data={chartData}>
                    <defs>
                      <linearGradient id="detailChart" x1="0" y1="0" x2="0" y2="1">
                        <stop offset="0%" stopColor="#d6a13b" stopOpacity={0.8} />
                        <stop offset="100%" stopColor="#d6a13b" stopOpacity={0.08} />
                      </linearGradient>
                    </defs>
                    <CartesianGrid strokeDasharray="3 3" stroke="#ccd9e4" />
                    <XAxis dataKey="timestamp" tickFormatter={(value) => formatLocalTime(String(value))} tickLine={false} axisLine={false} />
                    <YAxis tickLine={false} axisLine={false} />
                    <Tooltip labelFormatter={(value) => formatDisplayDateTime(String(value))} />
                    <Area type="monotone" dataKey="radiation" stroke="#a47415" fill="url(#detailChart)" strokeWidth={2} />
                  </AreaChart>
                </ResponsiveContainer>
              ) : (
                <p className="section-description">
                  Timeline alignment is live, but numerical SARAH-style trend derivation is not rendered inside the product page yet.
                </p>
              )}
            </div>
          </div>
        ) : null}

        {tab === "metadata" ? (
          <div className="metadata-list">
            {Object.entries(product.metadata).map(([key, value]) => (
              <div key={key} className="metadata-row">
                <dt>{key.replaceAll("_", " ")}</dt>
                <dd>{value}</dd>
              </div>
            ))}
            <div className="metadata-row">
              <dt>Known limitation</dt>
              <dd>{product.limitations}</dd>
            </div>
            <div className="metadata-row">
              <dt>Why selected</dt>
              <dd>{product.why_selected}</dd>
            </div>
            <div className="metadata-row">
              <dt>Why not the others</dt>
              <dd>{product.why_not_others}</dd>
            </div>
          </div>
        ) : null}

        {tab === "files" ? (
          <div className="file-grid">
            {product.entries.map((entry) => (
              <article key={entry.id} className="file-card">
                <div className="card-header-row">
                  <strong>{entry.label}</strong>
                  <span className={`status-pill ${statusTone(entry.access_status)}`}>{statusLabel(entry.access_status)}</span>
                </div>
                <p>{entry.file_name}</p>
                <dl className="card-meta">
                  <div>
                    <dt>Format</dt>
                    <dd>{entry.format}</dd>
                  </div>
                  <div>
                    <dt>Size</dt>
                    <dd>{entry.size_label}</dd>
                  </div>
                  <div>
                    <dt>Type</dt>
                    <dd>{entry.type}</dd>
                  </div>
                </dl>
                {entry.note ? <p className="note-inline">{entry.note}</p> : null}
              </article>
            ))}
          </div>
        ) : null}

        {tab === "downloads" ? (
          <div className="download-action-grid">
            <button
              type="button"
              className="button button-primary"
              onClick={() =>
                createJobMutation.mutate({
                  productId,
                  mode: "metadata",
                  destination: "local",
                })
              }
            >
              Download metadata
            </button>
            <button
              type="button"
              className="button button-secondary"
              onClick={() =>
                createJobMutation.mutate({
                  productId,
                  mode: "payload",
                  destination: "local",
                })
              }
            >
              Download payload
            </button>
          </div>
        ) : null}

        {tab === "provenance" ? (
          <div className="provenance-list">
            {product.provenance.map((item) => (
              <article key={item} className="provenance-card">
                {item}
              </article>
            ))}
          </div>
        ) : null}
      </section>
    </div>
  );
}
