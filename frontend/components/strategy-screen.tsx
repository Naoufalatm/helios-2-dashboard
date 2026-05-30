"use client";

import { motion } from "framer-motion";
import { useQuery } from "@tanstack/react-query";

import { getCollections, getDecisionMatrix } from "@/lib/api";
import { CollectionCard, DecisionTable, LoadingCard, SectionHeading } from "@/components/helios-ui";

export function StrategyScreen() {
  const collectionsQuery = useQuery({ queryKey: ["collections"], queryFn: getCollections });
  const decisionMatrixQuery = useQuery({ queryKey: ["decision-matrix"], queryFn: getDecisionMatrix });

  return (
    <div className="page-stack">
      <section className="story-hero">
        <p className="section-eyebrow">Presentation mode</p>
        <h1>The EUMETSAT-only stack is intentionally small because the signals are complementary, not redundant.</h1>
        <p>
          This page is designed for supervisor and demo use. It explains why we reduced the candidate set, how the four
          chosen families work together, and why AMV stays optional while other products remain future work.
        </p>
      </section>

      <section className="story-grid">
        <motion.article className="story-card" whileHover={{ y: -4 }}>
          <h2>SEVIRI L1.5</h2>
          <p>Raw cloud evolution signal. This is the visual backbone that carries motion, texture, and edges.</p>
        </motion.article>
        <motion.article className="story-card" whileHover={{ y: -4 }}>
          <h2>Cloud Mask / Type</h2>
          <p>Explicit scene structure. It tells us where clouds are and what broad regime dominates.</p>
        </motion.article>
        <motion.article className="story-card" whileHover={{ y: -4 }}>
          <h2>Cloud Top / Analysis</h2>
          <p>Physical cloud context. It separates shallow and deeper cloud structures that matter radiatively.</p>
        </motion.article>
        <motion.article className="story-card" whileHover={{ y: -4 }}>
          <h2>SARAH-3</h2>
          <p>Radiation objective. It keeps the forecast story tied to the quantity the project actually cares about.</p>
        </motion.article>
      </section>

      <section className="panel">
        <SectionHeading
          eyebrow="Data story"
          title="The four-family argument in one sentence"
          description="SEVIRI gives raw cloud evolution, Cloud Mask gives explicit scene structure, Cloud Top gives physical context, and SARAH-3 gives the radiation objective. AMV is optional only if explicit motion support still needs help."
        />
        <div className="collection-grid">
          {collectionsQuery.isLoading
            ? Array.from({ length: 4 }, (_, index) => <LoadingCard key={index} />)
            : collectionsQuery.data?.map((item) => <CollectionCard key={item.id} item={item} />)}
        </div>
      </section>

      <section className="panel">
        <SectionHeading
          eyebrow="Why not the others?"
          title="Friendly exclusion logic"
          description="Excluded does not mean useless. It means not first-priority for a clear, stable, EUMETSAT-only version-1 product."
        />
        {decisionMatrixQuery.isLoading ? <LoadingCard /> : <DecisionTable rows={decisionMatrixQuery.data ?? []} />}
      </section>
    </div>
  );
}
