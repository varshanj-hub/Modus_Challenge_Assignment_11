"""Aligner tests. The scoring and bucketing logic is pure, so it is fully
testable with fakes — no database, no embeddings, no model."""

import pytest

from pxrs.core.models import AlignmentCandidate, Node, NodeType, Provenance
from pxrs.pipeline.aligner import (
    ActivityAligner,
    AlignmentStats,
    build_candidate,
    classify,
)


def candidate(similarity, overlap=0.0, verified=None):
    return AlignmentCandidate(
        source_id=1, target_id=2, source_name="a", target_name="b",
        similarity=similarity, token_overlap=overlap, verified=verified,
    )


class TestScoring:
    def test_blend_weights_similarity_more_than_overlap(self):
        assert candidate(1.0, 0.0).score == pytest.approx(0.75)
        assert candidate(0.0, 1.0).score == pytest.approx(0.25)

    def test_verification_boosts_and_penalises(self):
        base = candidate(0.8, 0.4).score
        assert candidate(0.8, 0.4, verified=True).score > base
        assert candidate(0.8, 0.4, verified=False).score < base

    def test_score_never_exceeds_one(self):
        assert candidate(1.0, 1.0, verified=True).score <= 1.0

    def test_rejection_penalty_is_severe_enough_to_drop_below_threshold(self):
        # A strong-looking pair the model rejects must not slip through.
        rejected = candidate(0.95, 0.9, verified=False)
        assert rejected.score < 0.55


class TestBucketing:
    def test_high_score_auto_accepts_without_a_model_call(self):
        assert classify(candidate(1.0, 1.0), accept=0.75, reject=0.55) == "accept"

    def test_middle_band_goes_to_verification(self):
        assert classify(candidate(0.8, 0.0), accept=0.75, reject=0.55) == "verify"

    def test_low_score_rejects(self):
        assert classify(candidate(0.2, 0.1), accept=0.75, reject=0.55) == "reject"

    def test_only_the_middle_band_costs_an_llm_call(self):
        buckets = [classify(candidate(s / 100), 0.75, 0.55) for s in range(0, 101)]
        verify_count = buckets.count("verify")
        # Roughly a fifth of the similarity range, not the whole thing.
        assert 0 < verify_count < len(buckets) / 2


class TestCandidateConstruction:
    def test_builds_from_a_search_row(self):
        row = {"id": 9, "name": "Resolve customer incidents",
               "description": "Resolve reported customer incidents promptly.",
               "similarity": 0.81}
        built = build_candidate(3, "Resolve incidents",
                                "Resolve incidents raised by customers", row)
        assert built.source_id == 3 and built.target_id == 9
        assert built.similarity == pytest.approx(0.81)
        assert built.token_overlap > 0

    def test_similarity_is_clamped(self):
        row = {"id": 1, "name": "x", "description": "", "similarity": 1.4}
        assert build_candidate(2, "y", "y", row).similarity == 1.0

    def test_negative_similarity_is_clamped(self):
        row = {"id": 1, "name": "x", "description": "", "similarity": -0.3}
        assert build_candidate(2, "y", "y", row).similarity == 0.0


class TestStats:
    def test_linked_is_the_sum_of_both_accept_paths(self):
        stats = AlignmentStats(auto_accepted=7, verified_accepted=3)
        assert stats.linked == 10

    def test_serialises_for_the_job_record(self):
        assert AlignmentStats(considered=5).as_dict()["considered"] == 5

    def test_readable_summary(self):
        assert "linked" in str(AlignmentStats(auto_accepted=2, considered=4))


class FakeNodeRepo:
    def __init__(self):
        self.calls = []

    def list_by_type_and_origin(self, node_type, origin, limit=5000):
        self.calls.append((node_type, origin, limit))
        return [
            Node(id=10, type=NodeType.ACTIVITY, name="PCF activity",
                 provenance=Provenance.ANCHOR, attributes={"origin": "pcf"})
        ]

    def list_by_type_and_origin_with_embeddings(self, node_type, origin, limit=5000,
                                                exclude_processed_rel=None,
                                                exclude_processed_quarantine_kind=None):
        self.calls.append(("with_embeddings", node_type, origin, limit,
                           exclude_processed_rel, exclude_processed_quarantine_kind))
        return [
            (Node(id=10, type=NodeType.ACTIVITY, name="PCF activity",
                  provenance=Provenance.ANCHOR,
                  attributes={"origin": "pcf"}), [0.1, 0.2])
        ]


class TestActivitySelection:
    def test_limit_applies_after_filtering_to_pcf_origin(self):
        repo = FakeNodeRepo()
        activities = ActivityAligner(node_repo=repo)._pcf_activities(limit=50)
        assert len(activities) == 1
        assert repo.calls == [(NodeType.ACTIVITY, "pcf", 50)]

    def test_run_uses_stored_embeddings_for_pcf_activities(self):
        repo = FakeNodeRepo()
        vectors = ActivityAligner(node_repo=repo)._pcf_activity_vectors(limit=50, resume=False)
        assert len(vectors) == 1
        assert vectors[0][1] == [0.1, 0.2]
        assert repo.calls == [
            ("with_embeddings", NodeType.ACTIVITY, "pcf", 50, None, None)
        ]


class FakeEdgeRepoForRun:
    """No-DB stand-in for run()'s target_counts() call and any persist."""

    def __init__(self, counts=None):
        self.counts = dict(counts or {})
        self.persisted = []

    def target_counts(self, rel):
        return dict(self.counts)

    def upsert(self, edge):
        self.persisted.append(edge)
        return 1


class FakeQuarantineRepoForRun:
    def __init__(self):
        self.added = []

    def add(self, **kwargs):
        self.added.append(kwargs)


class TestResumability:
    """A naive re-run re-considers every PCF activity, including ones
    already linked or quarantined - burning quota re-verifying work already
    paid for. resume=True (the default) must exclude those."""

    def test_default_run_excludes_already_processed_activities(self):
        repo = FakeNodeRepo()
        ActivityAligner(node_repo=repo)._pcf_activity_vectors(limit=50)
        assert repo.calls == [
            ("with_embeddings", NodeType.ACTIVITY, "pcf", 50,
             "aligns_with", "alignment")
        ]

    def test_force_full_rerun_passes_no_exclusion(self):
        repo = FakeNodeRepo()
        ActivityAligner(node_repo=repo)._pcf_activity_vectors(limit=50, resume=False)
        assert repo.calls == [
            ("with_embeddings", NodeType.ACTIVITY, "pcf", 50, None, None)
        ]

    def test_run_defaults_to_resumable(self):
        repo = FakeNodeRepo()
        ActivityAligner(
            node_repo=repo, edge_repo=FakeEdgeRepoForRun(),
            quarantine_repo=FakeQuarantineRepoForRun(),
        ).run(limit=50)
        assert repo.calls[0][4] == "aligns_with"
        assert repo.calls[0][5] == "alignment"


class FakeNodeRepoForHubCap:
    """Feeds one PCF activity per queued embedding-vector call, and returns
    a scripted list of `nearest()` candidate rows for each activity in turn."""

    def __init__(self, activities, candidate_rows_per_activity):
        self._activities = activities
        self._rows_queue = list(candidate_rows_per_activity)

    def list_by_type_and_origin_with_embeddings(self, node_type, origin, limit=5000,
                                                exclude_processed_rel=None,
                                                exclude_processed_quarantine_kind=None):
        return self._activities

    def nearest(self, embedding, node_type, limit=8, origin=None):
        return self._rows_queue.pop(0)


def hub_row(target_id, name, similarity=0.9):
    return {"id": target_id, "name": name, "description": name,
            "similarity": similarity}


class TestHubCap:
    """A small number of generic O*NET tasks otherwise absorb many
    semantically-distinct PCF activities - measured live, see
    DEFAULT_MAX_PER_TARGET's docstring and VERIFICATION_REPORT.md."""

    def test_candidate_at_cap_is_quarantined_not_linked(self):
        activity = Node(id=1, type=NodeType.ACTIVITY, name="Some PCF activity",
                        provenance=Provenance.ANCHOR, attributes={"origin": "pcf"})
        repo = FakeNodeRepoForHubCap(
            [(activity, [0.1, 0.2])],
            [[hub_row(999, "The hub task")]],
        )
        edges = FakeEdgeRepoForRun(counts={999: 5})
        quarantine = FakeQuarantineRepoForRun()
        stats = ActivityAligner(
            node_repo=repo, edge_repo=edges, quarantine_repo=quarantine,
            max_per_target=5,
        ).run(limit=1, resume=False)

        assert stats.capped == 1
        assert stats.linked == 0
        assert edges.persisted == []
        assert "hub cap" in quarantine.added[0]["reason"]

    def test_next_best_candidate_used_when_top_is_capped(self):
        activity = Node(id=1, type=NodeType.ACTIVITY, name="Some PCF activity",
                        provenance=Provenance.ANCHOR, attributes={"origin": "pcf"})
        repo = FakeNodeRepoForHubCap(
            [(activity, [0.1, 0.2])],
            [[hub_row(999, "The hub task", similarity=0.95),
              hub_row(888, "A less similar but not-capped task", similarity=0.80)]],
        )
        edges = FakeEdgeRepoForRun(counts={999: 5})
        quarantine = FakeQuarantineRepoForRun()
        stats = ActivityAligner(
            node_repo=repo, edge_repo=edges, quarantine_repo=quarantine,
            max_per_target=5, accept_threshold=0.5, reject_threshold=0.0,
        ).run(limit=1, resume=False)

        assert stats.capped == 0
        assert stats.auto_accepted == 1
        assert edges.persisted[0].target_id == 888

    def test_count_increments_within_a_single_run(self):
        """The cap must hold across activities processed in the same run,
        not just against edges that existed before it started."""
        a1 = Node(id=1, type=NodeType.ACTIVITY, name="First activity",
                  provenance=Provenance.ANCHOR, attributes={"origin": "pcf"})
        a2 = Node(id=2, type=NodeType.ACTIVITY, name="Second activity",
                  provenance=Provenance.ANCHOR, attributes={"origin": "pcf"})
        repo = FakeNodeRepoForHubCap(
            [(a1, [0.1, 0.2]), (a2, [0.1, 0.2])],
            [[hub_row(999, "The hub task")], [hub_row(999, "The hub task")]],
        )
        edges = FakeEdgeRepoForRun(counts={})
        quarantine = FakeQuarantineRepoForRun()
        stats = ActivityAligner(
            node_repo=repo, edge_repo=edges, quarantine_repo=quarantine,
            max_per_target=1, accept_threshold=0.5, reject_threshold=0.0,
        ).run(limit=2, resume=False)

        assert stats.auto_accepted == 1
        assert stats.capped == 1
