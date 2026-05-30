# Target Architecture

## Frontend

- `app/discover`: landing, discover, and curated search experience.
- `app/collections`: family-by-family overview of the selected stack.
- `app/products/[id]`: product explanation, metadata, files, provenance, and download actions.
- `app/timeline`: frame stepping and playback across synchronized families.
- `app/workbench`: side-by-side comparison and interpretation area.
- `app/downloads`: licence-aware jobs and provenance history.
- `app/strategy`: presentation-friendly data story mode.
- `app/about-data`: educational microcopy and glossary layer.

The frontend uses React Query for caching, Framer Motion for gentle transitions, Recharts for scientific trend views, and a shared UI layer for cards, previews, tables, and status states.

## Backend

- `app/api/v1/routes/catalog.py`: curated search and collection overview.
- `app/api/v1/routes/products.py`: product detail, preview generation, timeline frames, workbench compare, and generated preview retrieval.
- `app/api/v1/routes/downloads.py`: job creation, job list, and job detail.
- `app/api/v1/routes/strategy.py`: decision-support matrix.
- `app/api/v1/routes/health.py`: environment and proxy readiness.
- `app/api/v1/routes/sarah.py`: SARAH-3 SIS map and site-series endpoints built from one shared query context.
- `app/services/source_page_service.py`: source-specific rendering, alignment, SARAH synchronization, and workbench comparison orchestration.
- `app/services/compare_fallbacks/`: deterministic generated proxy builders for Cloud Mask, Cloud Top, and SARAH comparison fallback.

The backend exposes a normalized product contract across the four core families and can run in three modes:

- `demo`: curated data for fast local development and supervisor-safe demos.
- `proxy`: optional normalization layer in front of an already secured upstream search or health service.
- `live`: direct EUMETSAT-backed mode with native SEVIRI rendering, decoded Cloud Mask and CTH layers, query-driven SARAH SIS maps plus multi-file site series, and explicit workbench provenance across exact, nearest, generated, and unavailable comparison states.

## Product model

Each product exposes a consistent contract:

- identity and collection metadata
- family, role, keep status, and interpretation summary
- Germany coverage note and spatial/time coverage
- payload access state and licensing note
- preview URL, file entries, provenance, and timeline frames

This keeps the frontend family-agnostic while still supporting the domain-specific story for SEVIRI, Cloud Mask, Cloud Top, and SARAH-3, while preserving enough source metadata to show exact-vs-nearest timing and real-vs-generated provenance honestly.
