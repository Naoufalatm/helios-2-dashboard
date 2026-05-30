"use client";

import { useDeferredValue, useState, startTransition } from "react";
import { useQuery } from "@tanstack/react-query";
import { Filter, Search, SlidersHorizontal } from "lucide-react";

import { getCollections, getDecisionMatrix, getHealth, searchProducts } from "@/lib/api";
import {
  CollectionCard,
  DecisionTable,
  EmptyState,
  InsightRail,
  LoadingCard,
  MetricCard,
  ProductCard,
  SectionHeading,
} from "@/components/helios-ui";

const FAMILY_FILTERS = [
  { value: "seviri", label: "SEVIRI L1.5" },
  { value: "cloud_mask", label: "Cloud Mask / Type" },
  { value: "cloud_top", label: "Cloud Top / Analysis" },
  { value: "sarah3", label: "SARAH-3" },
];

const AVAILABILITY_FILTERS = [
  { value: "", label: "All access states" },
  { value: "downloadable", label: "Payload available" },
  { value: "metadata_only", label: "Metadata only" },
  { value: "restricted", label: "Restricted payload" },
];

export function DiscoverScreen() {
  const [query, setQuery] = useState("");
  const [families, setFamilies] = useState<string[]>([]);
  const [availability, setAvailability] = useState("");
  const deferredQuery = useDeferredValue(query);

  const collectionsQuery = useQuery({ queryKey: ["collections"], queryFn: getCollections });
  const decisionMatrixQuery = useQuery({ queryKey: ["decision-matrix"], queryFn: getDecisionMatrix });
  const healthQuery = useQuery({ queryKey: ["health"], queryFn: getHealth });
  const searchQuery = useQuery({
    queryKey: ["catalog-search", deferredQuery, families, availability],
    queryFn: () =>
      searchProducts({
        q: deferredQuery || undefined,
        family: families.length ? families : undefined,
        availability: availability || undefined,
        keep_status: "core",
        roi: "germany",
      }),
  });

  const toggleFamily = (family: string) => {
    startTransition(() => {
      setFamilies((current) =>
        current.includes(family) ? current.filter((value) => value !== family) : [...current, family],
      );
    });
  };

  return (
    <div className="page-stack">
      <section className="hero-panel">
        <div className="hero-copy">
          <p className="section-eyebrow">Explainable scientific workbench</p>
          <h1>
            A Germany-focused EUMETSAT dashboard built around four complementary signals, not a generic file browser.
          </h1>
          <p>
            Helios Data Hub keeps the supervisor story obvious: SEVIRI shows raw cloud evolution, Cloud Mask adds
            structure, Cloud Top adds physical context, and SARAH-3 keeps the irradiance objective visible.
          </p>
          <div className="hero-actions">
            <a className="button button-primary" href="#catalog">
              Explore the curated catalog
            </a>
            <a className="button button-secondary" href="/strategy">
              Open Data Story mode
            </a>
          </div>
        </div>
        <div className="hero-metrics">
          <MetricCard label="Core now" value="4 families" caption="A compact, defendable version-1 stack" />
          <MetricCard label="Optional later" value="AMV" caption="Add explicit motion only if advection still needs help" />
          <MetricCard
            label="Backend mode"
            value={healthQuery.data?.mode ?? "loading"}
            caption={healthQuery.data?.search_status ?? "Checking search readiness"}
          />
        </div>
      </section>

      <section className="panel">
        <SectionHeading
          eyebrow="Why this stack"
          title="Four roles, one forecasting story"
          description="Each core family solves a distinct problem. That complementarity is what makes the dashboard convincing to non-expert reviewers and useful for actual model design."
        />
        <div className="collection-grid">
          {collectionsQuery.isLoading
            ? Array.from({ length: 4 }, (_, index) => <LoadingCard key={index} />)
            : collectionsQuery.data?.map((item) => <CollectionCard key={item.id} item={item} />)}
        </div>
      </section>

      <section className="content-grid" id="catalog">
        <div className="catalog-main">
          <div className="panel">
            <SectionHeading
              eyebrow="Curated search"
              title="Search only the selected version-1 families"
              description="The default catalog stays focused on Germany-relevant EUMETSAT and CM SAF products. That keeps discovery fast and the interpretation layer clean."
              actions={
                <div className="inline-chip">
                  <Filter size={14} />
                  Germany preset ROI
                </div>
              }
            />
            <div className="filter-toolbar">
              <label className="search-box">
                <Search size={16} />
                <input
                  type="search"
                  value={query}
                  onChange={(event) => setQuery(event.target.value)}
                  placeholder="Search by family, collection, or interpretation"
                  aria-label="Search products"
                />
              </label>
              <div className="chip-row">
                {FAMILY_FILTERS.map((item) => (
                  <button
                    key={item.value}
                    type="button"
                    className={`chip${families.includes(item.value) ? " active" : ""}`}
                    onClick={() => toggleFamily(item.value)}
                  >
                    {item.label}
                  </button>
                ))}
              </div>
              <div className="select-row">
                <label className="select-field">
                  <SlidersHorizontal size={16} />
                  <select value={availability} onChange={(event) => setAvailability(event.target.value)}>
                    {AVAILABILITY_FILTERS.map((item) => (
                      <option key={item.value || "all"} value={item.value}>
                        {item.label}
                      </option>
                    ))}
                  </select>
                </label>
              </div>
            </div>
            <div className="product-grid">
              {searchQuery.isLoading
                ? Array.from({ length: 4 }, (_, index) => <LoadingCard key={index} />)
                : searchQuery.data?.results.map((product) => <ProductCard key={product.id} product={product} />)}
            </div>
            {!searchQuery.isLoading && searchQuery.data?.results.length === 0 ? (
              <EmptyState
                title="No products matched this filter state"
                body="Try clearing the search term or switching back to the Germany default filters."
              />
            ) : null}
          </div>

          <div className="panel">
            <SectionHeading
              eyebrow="Supervisor-ready comparison"
              title="Why these products, and why not the others?"
              description="The dashboard carries the decision logic with it, so the reduced stack feels intentional rather than incomplete."
            />
            {decisionMatrixQuery.isLoading ? <LoadingCard /> : <DecisionTable rows={decisionMatrixQuery.data ?? []} />}
          </div>
        </div>

        {searchQuery.data ? <InsightRail insight={searchQuery.data.insight} /> : null}
      </section>
    </div>
  );
}
