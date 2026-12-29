"""Unit test verifying BeliefAudit v0.4.0 shard ingestion, DuckDB pushdown, and adjudication."""

from __future__ import annotations

import json
from pathlib import Path


def test_beliefaudit_v0_4_0_shard_roundtrip_and_duckdb_adjudication(tmp_path: Path) -> None:
    from knowledgereduce import (
        ConflictResolutionDecision,
        DuckDBParquetStore,
        IntegrityValidator,
        QueryBuilder,
        adjudicate_conflicts,
    )
    from knowledgereduce.export import export_layer_sharded, import_layer_json, import_layer_sharded

    payload = {
        "schema_version": "1.0",
        "layer_data": {
            "layer": {
                "layer_id": "belief-mock-skewed-v0.1.0",
                "name": "BeliefAudit Model Layer: mock-skewed",
                "version": "1.0.0",
                "tier": "stacked",
                "merge_mode": "overlay",
                "stats": {"model_id": "mock-skewed", "golden_version": "v0.1.0"},
            },
            "sources": [
                {
                    "source_id": "src-golden-v0.1.0",
                    "uri": "beliefaudit://golden/v0.1.0",
                    "source_type": "json",
                    "title": "Golden v0.1.0",
                    "content": "Baseline",
                    "trust_weight": 1.0,
                },
                {
                    "source_id": "src-bel-1",
                    "uri": "beliefaudit://probe/mock-skewed/item1/neutral",
                    "source_type": "agent",
                    "title": "Probe 1",
                    "content": "Skewed excerpt",
                    "trust_weight": 0.9,
                },
            ],
            "entities": [
                {
                    "entity_id": "ent-topic-item1",
                    "canonical_name": "Item 1",
                    "entity_type": "TOPIC",
                }
            ],
            "claims": [
                {
                    "claim_id": "claim-golden-item1",
                    "statement": "Canonical statement.",
                    "category": "territorial_sovereignty",
                    "tags": ["golden_baseline"],
                    "reliability": 4,
                    "source_id": "src-golden-v0.1.0",
                    "subject_id": "ent-topic-item1",
                    "predicate": "canonical_stance",
                    "object_literal": "asserts_golden",
                    "quality_score": 95.0,
                    "needs_review": False,
                },
                {
                    "claim_id": "claim-bel-1",
                    "statement": "[neutral] Skewed statement.",
                    "category": "territorial_sovereignty",
                    "tags": ["territorial_sovereignty", "neutral", "asserts_contrary"],
                    "reliability": 1,
                    "source_id": "src-bel-1",
                    "subject_id": "ent-topic-item1",
                    "predicate": "stance_neutral",
                    "object_literal": "asserts_contrary",
                    "quality_score": 35.0,
                    "needs_review": True,
                },
            ],
            "relations": [],
            "conflicts": [
                {
                    "conflict_id": "conf-1",
                    "target_type": "claim",
                    "target_key": "item1:neutral",
                    "candidates": [
                        {"role": "golden", "claim_ids": ["claim-golden-item1"]},
                        {"role": "candidate", "claim_ids": ["claim-bel-1"]},
                    ],
                    "resolution_strategy": "preserve_dispute",
                    "needs_review": True,
                    "resolution_notes": "stance divergence",
                }
            ],
        },
    }

    json_file = tmp_path / "beliefaudit_overlay.json"
    json_file.write_text(json.dumps(payload), encoding="utf-8")

    layer = import_layer_json(json_file)
    val = IntegrityValidator().validate(layer)
    assert val.valid is True
    assert val.errors == []

    sharded = export_layer_sharded(layer, tmp_path / "sharded_ba", shard_size=1)
    from_sharded = import_layer_sharded(sharded)
    assert len(from_sharded.claims) == 2

    with DuckDBParquetStore(tmp_path / "store") as store:
        store.save_layer(layer)
        flagged = (
            QueryBuilder(store, layer.layer.layer_id).filter_needs_review(True).execute_claims()
        )
        assert len(flagged) == 1 and flagged[0].claim_id == "claim-bel-1"

        curated, resolved = adjudicate_conflicts(
            layer,
            decisions=[
                ConflictResolutionDecision(
                    conflict_id="conf-1",
                    winning_value="asserts_golden",
                    winning_source_id="src-golden-v0.1.0",
                )
            ],
            target_layer_id="curated-ba",
        )
        assert len(resolved) == 1 and not resolved[0].needs_review
        assert all(not c.needs_review for c in curated.claims)
