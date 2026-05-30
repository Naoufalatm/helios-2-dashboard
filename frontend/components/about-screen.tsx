"use client";

import { useQuery } from "@tanstack/react-query";

import { LoadingCard, SectionHeading } from "@/components/helios-ui";
import { getCollections, getDecisionMatrix } from "@/lib/api";

export function AboutScreen() {
  const collectionsQuery = useQuery({ queryKey: ["collections"], queryFn: getCollections });
  const matrixQuery = useQuery({ queryKey: ["decision-matrix"], queryFn: getDecisionMatrix });

  return (
    <div className="page-stack source-page-stack">
      <section className="source-hero about-hero">
        <div className="source-hero-copy">
          <p className="section-eyebrow">About The Data</p>
          <h1>The four selected EUMETSAT sources work together, not in isolation.</h1>
          <p>
            Helios Data Hub keeps the scientific story intentionally small: SEVIRI provides cloud evolution, Cloud
            Mask / Type clarifies scene structure, CTH adds physical cloud context, and SARAH-3 keeps the radiation
            objective visible.
          </p>
        </div>
        <div className="flow-diagram">
          <div className="flow-node">
            <strong>SEVIRI</strong>
            <span>Cloud evolution</span>
          </div>
          <div className="flow-arrow" />
          <div className="flow-node">
            <strong>Cloud Mask / Type</strong>
            <span>Scene structure</span>
          </div>
          <div className="flow-arrow" />
          <div className="flow-node">
            <strong>CTH</strong>
            <span>Physical cloud context</span>
          </div>
          <div className="flow-arrow" />
          <div className="flow-node">
            <strong>SARAH-3</strong>
            <span>Radiation target</span>
          </div>
        </div>
      </section>

      <section className="panel-dark about-stack-panel">
        <SectionHeading
          eyebrow="Selected Stack"
          title="Why these four sources stayed in version 1"
          description="Each card keeps the language short and demo-friendly while matching the validated workflow logic behind the rebuild."
        />
        <div className="about-card-grid polished">
          {collectionsQuery.isLoading
            ? Array.from({ length: 4 }, (_, index) => <LoadingCard key={index} />)
            : collectionsQuery.data
                ?.filter((item) => item.status === "core")
                .map((item) => (
                  <article key={item.id} className="about-card">
                    <p className="section-eyebrow">{item.plain_label}</p>
                    <h2>{item.title}</h2>
                    <p>{item.what_it_is}</p>
                    <div className="about-note">
                      <strong>Why it was selected</strong>
                      <p>{item.why_selected}</p>
                    </div>
                    <div className="about-note">
                      <strong>Germany relevance</strong>
                      <p>{item.germany_note}</p>
                    </div>
                  </article>
                ))}
        </div>
      </section>

      <section className="panel-dark about-decision-panel">
        <SectionHeading
          eyebrow="Decision Support"
          title="Why not the others first?"
          description="The first release stays intentionally small so the supervisor story remains clear, explainable, and technically defensible."
        />
        <div className="decision-table">
          <div className="decision-table-head">
            <span>Source</span>
            <span>Status</span>
            <span>Role</span>
            <span>Reasoning</span>
          </div>
          {matrixQuery.isLoading
            ? Array.from({ length: 5 }, (_, index) => <LoadingCard key={index} />)
            : matrixQuery.data?.map((row) => (
                <article key={row.label} className="decision-table-row">
                  <strong>{row.label}</strong>
                  <span className={`mini-pill status-${row.status}`}>{row.status}</span>
                  <span>{row.role_in_skyfusion}</span>
                  <p>{row.reasoning}</p>
                </article>
              ))}
        </div>
      </section>
    </div>
  );
}
