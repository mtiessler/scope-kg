from __future__ import annotations
import logging
from contextlib import asynccontextmanager
from typing import AsyncGenerator

import asyncio
from typing import Optional

from fastapi import FastAPI, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware

from .config import get_settings
from .models import HealthResponse, QueryRequest, QueryResponse
from .pipeline import _TECH_TRANSFER_MAX_ANSWERS, QueryPipeline

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(name)s — %(message)s",
)
logger = logging.getLogger(__name__)

# Module-level pipeline instance (created once on startup)
_pipeline: QueryPipeline | None = None

# Templates the pipeline implements; keep in sync with QueryPipeline.run
VALID_TEMPLATES = frozenset(
    {"latent_collab", "expert_finding", "tech_transfer", "collaboration_network"}
)


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncGenerator[None, None]:
    global _pipeline
    settings = get_settings()
    _pipeline = QueryPipeline(settings)
    logger.info("QueryPipeline initialised (neo4j=%s, opensearch=%s:%d)",
                settings.neo4j_uri, settings.opensearch_host, settings.opensearch_port)
    # Fill the tech-transfer unit cache in the background (about 5 s).
    asyncio.get_running_loop().run_in_executor(None, _warm_tech_transfer_counts)
    yield
    if _pipeline:
        _pipeline._neo4j.close()
    logger.info("QueryPipeline shut down")


app = FastAPI(
    title="SCOPE Query API",
    description="Neuro-symbolic query pipeline for SCOPE institutional knowledge graph",
    version="1.0.4",
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["GET", "POST"],
    allow_headers=["*"],
)


# ---------------------------------------------------------------------------
# Routes
# ---------------------------------------------------------------------------

@app.get("/health", response_model=HealthResponse, tags=["system"])
async def health() -> HealthResponse:
    if _pipeline is None:
        raise HTTPException(status_code=503, detail="Pipeline not ready")
    return HealthResponse(
        status="ok",
        neo4j=_pipeline._neo4j.is_connected(),
        opensearch=_pipeline._os.is_connected(),
    )


@app.post("/query", response_model=QueryResponse, tags=["reasoning"])
async def query(request: QueryRequest) -> QueryResponse:
    """
    Run the full neuro-symbolic query pipeline:
    1. Retrieve seed entities from OpenSearch
    2. Extract 2-hop subgraph from Neo4j
    3. Evaluate Datalog-style rules
    4. Return answers + derivation traces + provenance
    """
    if _pipeline is None:
        raise HTTPException(status_code=503, detail="Pipeline not ready")

    if request.template not in VALID_TEMPLATES:
        raise HTTPException(
            status_code=400,
            detail=f"Unknown template '{request.template}'. Choose from: {sorted(VALID_TEMPLATES)}",
        )

    try:
        result = _pipeline.run(
            template=request.template,
            question=request.question,
            topic=request.topic,
            unit=request.unit,
            expert_threshold=request.expert_threshold,
        )
    except Exception as exc:
        logger.exception("Pipeline error for request: %s", request)
        raise HTTPException(status_code=500, detail=str(exc)) from exc

    return result


@app.get("/templates", tags=["reasoning"])
async def list_templates() -> dict:
    """List available query templates and their descriptions."""
    return {
        "templates": [
            {
                "id": "latent_collab",
                "label": "Latent Collaboration",
                "description": "Find researchers who are both experts on the same topic but have never co-authored",
                "parameters": ["topic", "unit"],
            },
            {
                "id": "expert_finding",
                "label": "Expert Finding",
                "description": "Find researchers with deep expertise in a given topic area",
                "parameters": ["topic", "unit"],
            },
            {
                "id": "tech_transfer",
                "label": "Technology Transfer",
                "description": "Identify publication → patent influence chains across researchers",
                "parameters": ["unit"],
            },
        ]
    }


@app.get("/units", tags=["reasoning"])
async def list_units(
    template: Optional[str] = Query(
        default=None,
        description="Set to 'tech_transfer' to list only units with at least one "
        "publication-to-patent answer, each with its tech_transfer_count.",
    ),
) -> dict:
    """List organisational units.

    With ``template=tech_transfer`` the list keeps only units for which POST
    /query tech_transfer returns at least one unit-filtered answer, sorted by
    ``tech_transfer_count`` (descending). The count is the number of answers
    before the 10-answer cap: one per (person, patent, publication), at most
    two publications per person and patent, publication year before patent
    year. ``tech_transfer_total`` is the same count for all of TU Wien.
    """
    if _pipeline is None:
        raise HTTPException(status_code=503, detail="Pipeline not ready")
    units = _pipeline._neo4j.list_units()
    if template is None:
        return {"units": units}
    if template != "tech_transfer":
        raise HTTPException(
            status_code=400,
            detail="Only template=tech_transfer supports unit filtering.",
        )
    labels = [u["label"] for u in units]
    counts, total = await asyncio.to_thread(_tech_transfer_counts, labels)
    filtered = [
        {**u, "tech_transfer_count": counts[u["label"]]}
        for u in units
        if counts.get(u["label"], 0) > 0
    ]
    filtered.sort(key=lambda u: (-u["tech_transfer_count"], u["label"]))
    return {
        "template": "tech_transfer",
        "tech_transfer_total": total,
        "max_answers": _TECH_TRANSFER_MAX_ANSWERS,
        "units": filtered,
    }


_tech_transfer_total: Optional[int] = None


def _tech_transfer_counts(labels: list) -> tuple:
    """Per-unit counts (cached in the pipeline) plus the all-TU-Wien count."""
    global _tech_transfer_total
    assert _pipeline is not None
    counts = _pipeline.tech_transfer_unit_counts(labels)
    if _tech_transfer_total is None:
        _tech_transfer_total = len(
            _pipeline._select_tech_transfer_rows(_pipeline._tech_transfer_chain_rows())
        )
    return counts, _tech_transfer_total


def _warm_tech_transfer_counts() -> None:
    try:
        assert _pipeline is not None
        _tech_transfer_counts([u["label"] for u in _pipeline._neo4j.list_units()])
        logger.info("Tech-transfer unit counts cached")
    except Exception:  # the endpoint recomputes on demand
        logger.warning("Could not warm tech-transfer unit counts", exc_info=True)
