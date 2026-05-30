"use client";

import { useQuery } from "@tanstack/react-query";

import { getCollections, getDecisionMatrix } from "@/lib/api";
import { CollectionCard, DecisionTable, LoadingCard, SectionHeading } from "@/components/helios-ui";

export function CollectionsScreen() {
  const collectionsQuery = useQuery({ queryKey: ["collections"], queryFn: getCollections });
  const decisionMatrixQuery = useQuery({ queryKey: ["decision-matrix"], queryFn: getDecisionMatrix });

  return (
    <div className="page-stack">
      <section className="hero-panel compact">
        <div className="hero-copy">
          <p className="section-eyebrow">Collections overview</p>
          <h1>The information architecture is built around four data families and one optional extension.</h1>
          <p>
            Each collection card explains what the data is, why it was selected, how it contributes to the model, and
            how it should be interpreted by a Germany-based solar forecasting user.
          </p>
        </div>
      </section>

      <section className="panel">
        <SectionHeading
          eyebrow="Core families"
          title="Version-1 collection registry"
          description="These four families remain visible across discover, product detail, workbench, and downloads so the dashboard feels cohesive."
        />
        <div className="collection-grid">
          {collectionsQuery.isLoading
            ? Array.from({ length: 4 }, (_, index) => <LoadingCard key={index} />)
            : collectionsQuery.data?.map((item) => <CollectionCard key={item.id} item={item} />)}
        </div>
      </section>

      <section className="panel">
        <SectionHeading
          eyebrow="Decision support"
          title="Complete review map"
          description="Optional, future, and excluded families stay visible here so supervisors can see the reduction logic, not just the final shortlist."
        />
        {decisionMatrixQuery.isLoading ? <LoadingCard /> : <DecisionTable rows={decisionMatrixQuery.data ?? []} />}
      </section>
    </div>
  );
}
