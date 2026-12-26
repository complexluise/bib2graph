"""El EnricherRef de cited_by refleja el proveedor activo (#344)."""

from __future__ import annotations

from typing import Any

import pyarrow as pa
import pytest

from bib2graph.cli._enrich import _extract_metrics, enrich_corpus
from bib2graph.constants import Col, CurationStatus
from bib2graph.corpus import Corpus, EnricherRef
from bib2graph.schemas import CORPUS_SCHEMA
from bib2graph.sources.registry import Provider

pytestmark = pytest.mark.unit


class _FakeSource:
    def fetch_citing_batch(
        self, ids: list[str], max_per_paper: int | None = None
    ) -> dict[str, list[str]]:
        return {i: ["W999"] for i in ids}

    def fetch_dois_for(self, ids: list[str]) -> dict[str, str]:
        return {}


def _corpus() -> Corpus:
    row: dict[str, Any] = {
        Col.ID: "p1",
        Col.SOURCE_ID: "W1",
        Col.TITLE: "t",
        Col.PROVIDER: "openalex",
        Col.IS_SEED: True,
        Col.CURATION_STATUS: CurationStatus.ACCEPTED,
    }
    return Corpus.from_arrow(pa.Table.from_pylist([row], schema=CORPUS_SCHEMA))


def test_s2_registra_s2_cited_by() -> None:
    out, metrics = enrich_corpus(
        _corpus(), _FakeSource(), pass_name="cited_by", provider=Provider.S2
    )
    assert [e.name for e in out.manifest.enrichers] == ["s2_cited_by"]
    assert metrics["citing_new"] == 1


def test_openalex_sigue_registrando_openalex_cited_by() -> None:
    out, _ = enrich_corpus(_corpus(), _FakeSource(), pass_name="cited_by")
    assert [e.name for e in out.manifest.enrichers] == ["openalex_cited_by"]


def test_manifest_viejo_openalex_cited_by_se_lee() -> None:
    c = _corpus()
    m = c.manifest.model_copy(
        update={
            "enrichers": [
                EnricherRef(
                    name="openalex_cited_by", params={"resolved": "3", "total": "2"}
                )
            ]
        }
    )
    metrics = _extract_metrics(c.with_manifest(m))
    assert metrics == {"citing_new": 3, "citing_targets": 2}
