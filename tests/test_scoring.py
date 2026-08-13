"""Scoring is pure arithmetic, so it is fully testable with no infrastructure."""

import pytest

from pxrs.scoring.metrics import (
    SkillProfile,
    ai_exposure,
    automation_potential,
    cascade_severity,
    centrality,
    normalise,
    reskilling_pressure,
    structural_prior,
)


def test_prior_is_half_when_skill_groups_balance():
    profiles = [SkillProfile(enduring=3.0, routine=3.0)]
    assert structural_prior(profiles) == pytest.approx(0.5)


def test_prior_rises_when_routine_dominates():
    routine_heavy = structural_prior([SkillProfile(enduring=1.0, routine=5.0)])
    enduring_heavy = structural_prior([SkillProfile(enduring=5.0, routine=1.0)])
    assert routine_heavy > 0.5 > enduring_heavy
    assert 0.0 <= enduring_heavy and routine_heavy <= 1.0


def test_prior_is_none_without_roles():
    assert structural_prior([]) is None


def test_automation_blend_respects_weights():
    value, inputs = automation_potential(0.0, 1.0, weight_prior=0.5, weight_llm=0.5)
    assert value == pytest.approx(0.5)
    assert inputs["confidence"] == 1.0


def test_automation_falls_back_to_llm_with_reduced_confidence():
    value, inputs = automation_potential(None, 0.8, 0.45, 0.55)
    assert value == pytest.approx(0.8)
    assert inputs["confidence"] == 0.5
    assert inputs["structural_prior"] is None


def test_exposure_is_importance_weighted_not_a_plain_mean():
    # High potential on the important task should dominate.
    value, inputs = ai_exposure([(0.9, 5.0), (0.1, 1.0)])
    assert value > 0.7
    assert inputs["activity_count"] == 2
    # A plain mean would be 0.5
    assert value != pytest.approx(0.5)


def test_exposure_handles_no_activities():
    value, inputs = ai_exposure([])
    assert value == 0.0
    assert "note" in inputs


def test_exposure_handles_zero_total_importance():
    value, _ = ai_exposure([(0.9, 0.0)])
    assert value == 0.0


def test_centrality_normalises():
    assert centrality(5, 10)[0] == pytest.approx(0.5)
    assert centrality(3, 0)[0] == 0.0


def test_cascade_decays_with_depth():
    weights = {"role": 1.0}
    near, _ = cascade_severity([("role", 1)], decay=0.6, type_weights=weights)
    far, _ = cascade_severity([("role", 3)], decay=0.6, type_weights=weights)
    assert near > far
    assert far == pytest.approx(0.36)


def test_cascade_records_breakdown():
    _, inputs = cascade_severity(
        [("role", 1), ("skill", 2)], decay=0.6,
        type_weights={"role": 1.0, "skill": 0.6},
    )
    assert inputs["by_type"] == {"role": 1, "skill": 1}
    assert inputs["by_depth"] == {"1": 1, "2": 1}


def test_cascade_empty():
    value, _ = cascade_severity([], 0.6, {})
    assert value == 0.0


def test_reskilling_combines_both_pressures():
    value, inputs = reskilling_pressure(5, 10, 4, 8)
    assert value == pytest.approx(0.5)
    assert inputs["declining_share"] == pytest.approx(0.5)


def test_reskilling_handles_zero_denominators():
    value, _ = reskilling_pressure(0, 0, 0, 0)
    assert value == 0.0


def test_normalise_flat_distribution_does_not_divide_by_zero():
    assert normalise({1: 0.4, 2: 0.4}) == {1: 0.0, 2: 0.0}


def test_normalise_spreads_to_unit_range():
    out = normalise({1: 2.0, 2: 4.0, 3: 6.0})
    assert out[1] == 0.0 and out[3] == 1.0 and out[2] == pytest.approx(0.5)


def test_all_metrics_stay_in_unit_range():
    assert 0.0 <= automation_potential(1.0, 1.0, 0.45, 0.55)[0] <= 1.0
    assert 0.0 <= ai_exposure([(1.0, 99.0)])[0] <= 1.0
