"""NR-P1-1 (stored briefs), NR-P1-3 (business tolerance) and NR-P2-1 (one verification per
admission). SYNTHETIC data; real HiGHS."""

from __future__ import annotations

import json
import os
import sqlite3
import subprocess
import sys
from collections.abc import Callable
from contextlib import closing
from decimal import Decimal
from fractions import Fraction
from pathlib import Path
from typing import Any

import pytest
from pydantic import ValidationError

from qorvexa.industrial.decision_intelligence import DecisionBrief
from qorvexa.industrial.formulation import ActorKind
from qorvexa.industrial.governance.authz import Principal, Role
from qorvexa.industrial.governance.decisions import DecisionError, DecisionHistory, Verdict
from qorvexa.industrial.governance.session import GovernedSessions
from qorvexa.industrial.governance.store import SqliteStore
from qorvexa.industrial.production_planning import ScenarioSpec, compile_problem
from qorvexa.industrial.production_planning.acceptance import (
    UNKNOWN_ACKNOWLEDGEMENT,
    BusinessStatus,
    BusinessTolerancePolicy,
    DeviationLimit,
    assess,
    observed_deviations,
)
from qorvexa.industrial.production_planning.admission import AdmissionPolicy
from qorvexa.industrial.tenancy import tenant_database
from qorvexa.solver_fabric import LPOrchestrator
from qorvexa.solver_fabric.highs_adapter import HighsAdapter
from qorvexa.verification import recheck as recheck_module
from qorvexa.verification.recheck import RECHECK_ID, SCALING_POLICY_ID
from tests.test_unit_aware_formulation import strict

TENANT = "acme"
PLANNER = Principal("pat", ActorKind.HUMAN, frozenset({Role.PLANNER}), tenant_id=TENANT)
APPROVER = Principal("ari", ActorKind.HUMAN, frozenset({Role.APPROVER}), tenant_id=TENANT)
SID = "GOV-1"
MACHINE_120 = ScenarioSpec.model_validate(
    {
        "scenario_id": "MACH120",
        "description": "SYNTHETIC",
        "changes": [{"kind": "capacity", "resource_id": "MACHINE", "capacity": "120"}],
    }
)
THIRDS = strict(a="3", b="7")  # 3*A <= 100 gives A = 33.33..., which binary64 cannot hold


class NoSolver:
    def solve_json(self, *a: object, **k: object) -> Any:
        raise AssertionError("approval must never call a solver")


def partition(path: Path) -> Path:
    """The tenant's own database file."""
    return tenant_database(path, TENANT)


def sessions(path: Path, *, solver: bool = True, **options: Any) -> GovernedSessions:
    orchestrator: Any = LPOrchestrator(HighsAdapter()) if solver else NoSolver()
    return GovernedSessions(SqliteStore(path), orchestrator, **options)


def decided(
    path: Path, facts: dict[str, str] | None = None, **options: Any
) -> tuple[GovernedSessions, DecisionBrief]:
    service = sessions(path, **options)
    service.create(PLANNER, SID, "[SYNTHETIC] governance")
    for key, value in (facts or strict()).items():
        service.assert_fact(PLANNER, SID, key, value)
    return service, service.run_decision(PLANNER, SID, [MACHINE_120])


def approve(
    service: GovernedSessions,
    brief: DecisionBrief,
    verdict: Verdict = Verdict.APPROVED,
    acknowledge: bool = True,
) -> Any:
    rec = brief.recommendation
    return service.decide_on(
        APPROVER,
        SID,
        brief.brief_sha256,
        verdict,
        rec.recommended_scenario_id,
        frozenset(rec.unresolved_assumptions) if acknowledge else frozenset(),
        "SYNTHETIC review of this recommendation",
    )


def refused(service: GovernedSessions, brief: DecisionBrief, code: str) -> None:
    before = service.history(SID, APPROVER)
    with pytest.raises(DecisionError) as caught:
        approve(service, brief)
    assert caught.value.code == code, caught.value
    assert service.history(SID, APPROVER) == before  # nothing was recorded


def reseal(brief: DecisionBrief, edit: Callable[[list[str]], list[str]]) -> DecisionBrief:
    """A brief whose evidence lines were changed and whose content hash is correct again."""
    import hashlib

    evidence = tuple(
        e.model_copy(update={"verification_levels": tuple(edit(list(e.verification_levels)))})
        for e in brief.evidence
    )
    draft = brief.model_copy(update={"evidence": evidence})
    digest = hashlib.sha256(draft.model_dump_json(exclude={"brief_sha256"}).encode()).hexdigest()
    return draft.model_copy(update={"brief_sha256": digest})


def plant(path: Path, brief: DecisionBrief, like: DecisionBrief, *, evidence: bool) -> None:
    """Store ``brief`` as if it had been saved earlier, optionally with ``like``'s inputs."""
    with closing(sqlite3.connect(partition(path))) as c, c:
        row = c.execute(
            "SELECT * FROM briefs WHERE brief_sha256=?", (like.brief_sha256,)
        ).fetchone()
        c.execute(
            "INSERT INTO briefs VALUES(?,?,?,?,?,?)",
            (row[0], brief.brief_sha256, row[2], row[3], row[4], brief.model_dump_json()),
        )
        if evidence:
            body = c.execute(
                "SELECT body FROM brief_evidence WHERE brief_sha256=?", (like.brief_sha256,)
            ).fetchone()[0]
            c.execute("INSERT INTO brief_evidence VALUES(?,?,?)", (SID, brief.brief_sha256, body))


# ------------------------------------------------------------------ NR-P1-1: stored briefs
def test_a_current_brief_is_reverified_without_a_solver_and_approved(tmp_path: Path) -> None:
    db = tmp_path / "g.db"
    _, brief = decided(db)
    restarted = sessions(db, solver=False)  # a new process lifetime, and no solver at all
    record = approve(restarted, brief)
    assert record.verdict is Verdict.APPROVED and record.approver_id == "ari"


def test_reverification_really_runs_the_current_verifier(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    db = tmp_path / "g.db"
    service, brief = decided(db)
    seen: list[str] = []
    original = recheck_module.recheck_result

    def counting(model: Any, result: Any, policy: Any = None) -> Any:
        seen.append(model.model_sha256)
        return original(model, result, policy)

    monkeypatch.setattr("qorvexa.industrial.production_planning.report.recheck_result", counting)
    approve(service, brief)
    assert sorted(seen) == sorted(e.model_sha256 for e in brief.evidence)


def test_a_verifier_that_now_refuses_the_stored_result_blocks_approval(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The metadata still looks current; only re-verification can notice."""
    service, brief = decided(tmp_path / "g.db")

    def now_refuses(model: Any, result: Any, policy: Any = None) -> Any:
        return recheck_module.Recheck(
            False, "PRIMAL_INFEASIBLE", "stricter", model.model_sha256, "p"
        )

    monkeypatch.setattr("qorvexa.industrial.production_planning.report.recheck_result", now_refuses)
    refused(service, brief, "NOT_REPRODUCIBLE")


OLD_RULES = "qorvexa.verification.recheck/5,qorvexa-recheck-scaling/4"
RULES = f"INDEPENDENT_GATE:rules={RECHECK_ID},{SCALING_POLICY_ID}"


@pytest.mark.parametrize(
    ("edit", "code"),
    [
        (
            lambda v: [x.replace(RULES, f"INDEPENDENT_GATE:rules={OLD_RULES}") for x in v],
            "STALE_VERIFICATION_RULES",
        ),
        (
            lambda v: [x.replace(SCALING_POLICY_ID, "qorvexa-recheck-scaling/99") for x in v],
            "STALE_VERIFICATION_RULES",
        ),
        (
            lambda v: [x for x in v if not x.startswith("INDEPENDENT_GATE:")],
            "VERIFICATION_EVIDENCE_INVALID",
        ),
        (
            lambda v: [x for x in v if not x.startswith("BUSINESS_ACCEPTANCE:")],
            "VERIFICATION_EVIDENCE_INVALID",
        ),
        (lambda v: [*v, RULES], "VERIFICATION_EVIDENCE_INVALID"),
        (
            lambda v: [
                "INDEPENDENT_GATE:status=NUMERICALLY_UNCERTAIN"
                if x.startswith("INDEPENDENT_GATE:status=")
                else x
                for x in v
            ],
            "VERIFICATION_NOT_ADMISSIBLE",
        ),
        (
            lambda v: [
                "BUSINESS_ACCEPTANCE:status=EXCEEDS_BUSINESS_LIMIT"
                if x.startswith("BUSINESS_ACCEPTANCE:status=")
                else x
                for x in v
            ],
            "BUSINESS_NOT_ACCEPTABLE",
        ),
    ],
    ids=["old-rules", "other-scaling", "no-gate", "no-business", "twice", "uncertain", "exceeds"],
)
def test_bad_metadata_is_refused_by_the_record_itself_and_by_the_service(
    tmp_path: Path, edit: Callable[[list[str]], list[str]], code: str
) -> None:
    db = tmp_path / "g.db"
    service, brief = decided(db)
    legacy = reseal(brief, edit)
    assert legacy.brief_sha256 != brief.brief_sha256
    with pytest.raises(DecisionError) as caught:  # no service needed to be refused
        DecisionHistory().record(
            brief=legacy,
            session_id=SID,
            formulation_record_sha256="0" * 64,
            principal=APPROVER,
            verdict=Verdict.APPROVED,
            scenario_id=legacy.recommendation.recommended_scenario_id,
            acknowledged=frozenset(legacy.recommendation.unresolved_assumptions),
            reason="SYNTHETIC replay of a stale brief",
            recorded_at="2026-11-28T00:00:00+00:00",
            brief_created_by="pat",
            allow_self_approval=False,
        )
    assert caught.value.code == code
    plant(db, legacy, brief, evidence=True)
    refused(service, legacy, code)


def test_a_legacy_brief_without_saved_inputs_fails_closed_but_stays_on_record(
    tmp_path: Path,
) -> None:
    db = tmp_path / "g.db"
    service, brief = decided(db)
    with closing(sqlite3.connect(partition(db))) as c, c:
        c.execute("DELETE FROM brief_evidence")
    refused(service, brief, "EVIDENCE_UNAVAILABLE")
    stored = SqliteStore(db).scoped(TENANT).get_brief(SID, brief.brief_sha256)[0]
    assert stored == brief  # not altered, not upgraded
    rejection = approve(service, brief, Verdict.REJECTED)  # recording a rejection stays possible
    assert rejection.verdict is Verdict.REJECTED


def test_a_forged_current_looking_brief_does_not_reproduce(tmp_path: Path) -> None:
    db = tmp_path / "g.db"
    service, brief = decided(db)
    forged = reseal(brief, lambda v: [*v, "VERIFIED_BY=somebody"])
    plant(db, forged, brief, evidence=True)
    refused(service, forged, "NOT_REPRODUCIBLE")


@pytest.mark.parametrize("tamper", ["objective", "primal", "garbage"])
def test_changed_stored_evidence_blocks_approval(tmp_path: Path, tamper: str) -> None:
    db = tmp_path / "g.db"
    service, brief = decided(db)
    with closing(sqlite3.connect(partition(db))) as c, c:
        body = json.loads(c.execute("SELECT body FROM brief_evidence").fetchone()[0])
        run = body["runs"][1]
        result = json.loads(run["result_json"])
        if tamper == "objective":
            result["objectiveValue"] += 100.0
        elif tamper == "primal":
            first = next(iter(result["primalSolution"]))
            result["primalSolution"][first] += 5.0
        run["result_json"] = "{" if tamper == "garbage" else json.dumps(result)
        c.execute("UPDATE brief_evidence SET body=?", (json.dumps(body),))
    with pytest.raises(DecisionError) as caught:
        approve(service, brief)
    assert caught.value.code in {"NOT_REPRODUCIBLE", "REVERIFICATION_FAILED"}
    assert service.history(SID, APPROVER).records == ()


def test_facts_changed_after_the_brief_block_approval(tmp_path: Path) -> None:
    service, brief = decided(tmp_path / "g.db")
    service.assert_fact(PLANNER, SID, "resource:MACHINE:capacity", "90")
    with pytest.raises(DecisionError) as caught:
        approve(service, brief)
    assert caught.value.code in {"STALE_FORMULATION", "REVERIFICATION_FAILED"}
    assert service.history(SID, APPROVER).records == ()


def policy(*limits: DeviationLimit, **changes: Any) -> BusinessTolerancePolicy:
    values: dict[str, Any] = {
        "policy_id": "synthetic",
        "version": "1",
        "approved_by": "SYNTHETIC process owner",
        "tenant_id": TENANT,
        "limits": limits,
    }
    return BusinessTolerancePolicy(**{**values, **changes})


def by_tenant(chosen: BusinessTolerancePolicy) -> dict[str, BusinessTolerancePolicy]:
    return {chosen.tenant_id: chosen}


def limit(quantity: str, ident: str, unit: str, most: str) -> DeviationLimit:
    return DeviationLimit(
        quantity=quantity,  # type: ignore[arg-type]
        id=ident,
        unit=unit,
        max_deviation=Decimal(most),
        source="SYNTHETIC test limit",
    )


def test_a_changed_business_policy_makes_old_briefs_stale(tmp_path: Path) -> None:
    db = tmp_path / "g.db"
    _, brief = decided(db)
    refused(
        sessions(db, solver=False, business_policies=by_tenant(policy())), brief, "NOT_REPRODUCIBLE"
    )


def test_a_brief_cannot_be_approved_twice_or_moved_to_another_session(tmp_path: Path) -> None:
    db = tmp_path / "g.db"
    service, brief = decided(db)
    approve(service, brief)
    with pytest.raises(DecisionError) as caught:
        approve(service, brief)
    assert caught.value.code == "ALREADY_DECIDED"
    service.create(PLANNER, "OTHER", "[SYNTHETIC] other")
    with pytest.raises(Exception, match="UNKNOWN_BRIEF"):
        service.decide_on(
            APPROVER,
            "OTHER",
            brief.brief_sha256,
            Verdict.APPROVED,
            "MACH120",
            frozenset(),
            "x" * 12,
        )


def test_replay_is_identical_in_another_process(tmp_path: Path) -> None:
    """Approval after a restart must not depend on hash ordering or process state."""
    db = tmp_path / "g.db"
    _, brief = decided(db, THIRDS)
    script = (
        "from pathlib import Path\n"
        "from tests.test_numerical_governance import SID, approve, sessions\n"
        "from qorvexa.industrial.governance.store import SqliteStore\n"
        f"db = Path(r'{db}')\n"
        f"brief = SqliteStore(db).scoped('acme').get_brief(SID, '{brief.brief_sha256}')[0]\n"
        "print(approve(sessions(db, solver=False), brief).verdict.value)\n"
    )
    backend = Path(__file__).resolve().parents[1]
    done = subprocess.run(  # noqa: S603 - this interpreter, a script written above
        [sys.executable, "-B", "-c", script],
        cwd=backend,
        env={
            **os.environ,
            "PYTHONHASHSEED": "12345",
            "PYTHONPATH": os.pathsep.join([str(backend / "src"), str(backend)]),
        },
        capture_output=True,
        text=True,
        timeout=180,
        check=False,
    )
    assert done.stdout.strip().endswith("APPROVED"), done.stderr[-1500:]


# ------------------------------------------------------------------ NR-P1-3: business limits
def test_without_limits_a_tolerance_plan_is_unknown_and_must_be_acknowledged(
    tmp_path: Path,
) -> None:
    service, brief = decided(tmp_path / "g.db", THIRDS)
    rec = brief.recommendation
    assert UNKNOWN_ACKNOWLEDGEMENT in rec.unresolved_assumptions, rec
    (baseline,) = [e for e in brief.evidence if e.scenario_id == "BASE"]
    assert "INDEPENDENT_GATE:status=WITHIN_TOLERANCE" in baseline.verification_levels
    assert "BUSINESS_ACCEPTANCE:status=UNKNOWN" in baseline.verification_levels
    assert "business acceptability UNKNOWN" in " ".join(brief.executive_summary)
    with pytest.raises(DecisionError, match="ASSUMPTIONS_NOT_ACKNOWLEDGED"):
        approve(service, brief, acknowledge=False)
    assert approve(service, brief).verdict is Verdict.APPROVED


def test_required_limits_that_are_missing_prevent_any_recommendation(tmp_path: Path) -> None:
    service, brief = decided(
        tmp_path / "g.db", THIRDS, business_policies=by_tenant(policy(require_known_limits=True))
    )
    assert brief.recommendation.status.value == "NO_VERIFIED_RECOMMENDATION"
    assert "not acceptable for business use" in brief.recommendation.reasons[0]
    assert brief.baseline_status == "VERIFIED_NUMERICAL_SOLUTION"  # mathematics is preserved
    with pytest.raises(DecisionError, match="NOT_APPROVABLE"):
        approve(service, brief)


THIRDS_LIMITS = (
    limit("product_quantity", "A", "piece", "0.001"),
    limit("product_quantity", "B", "piece", "0.001"),
    limit("resource_usage", "MACHINE", "h", "0.001"),
    limit("resource_usage", "LABOR", "h", "0.001"),
)


def test_explicit_limits_make_the_plan_acceptable_with_provenance(tmp_path: Path) -> None:
    chosen = policy(*THIRDS_LIMITS, require_known_limits=True)
    service, brief = decided(tmp_path / "g.db", THIRDS, business_policies=by_tenant(chosen))
    assert UNKNOWN_ACKNOWLEDGEMENT not in brief.recommendation.unresolved_assumptions
    for entry in brief.evidence:
        assert f"BUSINESS_ACCEPTANCE:policy={chosen.reference}" in entry.verification_levels
    assert approve(service, brief).verdict is Verdict.APPROVED


def test_an_exceeded_limit_is_never_recommended(tmp_path: Path) -> None:
    tight = policy(
        limit("resource_usage", "MACHINE", "h", "0"),
        limit("product_quantity", "A", "piece", "0"),
    )
    service, brief = decided(tmp_path / "g.db", THIRDS, business_policies=by_tenant(tight))
    assert brief.recommendation.status.value == "NO_VERIFIED_RECOMMENDATION"
    with pytest.raises(DecisionError, match="NOT_APPROVABLE"):
        approve(service, brief)


def large() -> Any:
    """A capacity of 1e12 hours and 2 kg of material, in different units."""
    from qorvexa.industrial.production_planning import validate_planning_dict
    from tests.test_production_planning import example_product_mix

    data = json.loads(json.dumps(example_product_mix(), default=str))
    machine = data["resources"][0]
    machine["capacity"] = "1000000000000"
    data["consumptions"] = [c for c in data["consumptions"] if c["resource_id"] == machine["id"]]
    for c in data["consumptions"]:
        c["amount_per_unit"] = "1"
    data["resources"] = [machine]
    for product in data["products"]:
        product.pop("max_quantity", None)
    return compile_problem(validate_planning_dict(data)).manifest


def judged(manifest: Any, chosen: BusinessTolerancePolicy | None, units: bool = True) -> Any:
    first, second = (v.variable_id for v in manifest.variables)
    reported = {first: 1e12 + 4.8e-4, second: 0.0}  # about 0.00049 h over 1e12 h
    return assess(chosen, observed_deviations(manifest, reported, {}), units_validated=units)


def test_at_1e12_what_is_judged_is_the_deviation_present_not_what_tolerance_allows() -> None:
    manifest = large()
    unit = manifest.constraints[0].unit
    ident = manifest.constraints[0].resource_id
    unknown = judged(manifest, None)
    assert unknown.status is BusinessStatus.UNKNOWN and not unknown.blocks_recommendation
    (found,) = unknown.deviations
    assert Fraction(found.observed) == Fraction(1e12 + 4.8e-4) - 10**12
    wide = judged(manifest, policy(limit("resource_usage", ident, unit, "0.001")))
    assert wide.status is BusinessStatus.WITHIN_BUSINESS_LIMITS
    narrow = judged(manifest, policy(limit("resource_usage", ident, unit, "0.0001")))
    assert narrow.status is BusinessStatus.EXCEEDS_BUSINESS_LIMIT and narrow.blocks_recommendation


def test_another_unit_is_never_converted_and_unvalidated_units_are_unknown() -> None:
    manifest = large()
    ident, unit = manifest.constraints[0].resource_id, manifest.constraints[0].unit
    mismatch = judged(manifest, policy(limit("resource_usage", ident, "minutes", "1000000")))
    assert mismatch.status is BusinessStatus.UNKNOWN and "nothing is converted" in mismatch.reason
    unvalidated = judged(manifest, policy(limit("resource_usage", ident, unit, "1")), units=False)
    assert unvalidated.status is BusinessStatus.UNKNOWN
    elsewhere = judged(manifest, policy(limit("product_quantity", ident, unit, "1")))
    assert elsewhere.status is BusinessStatus.UNKNOWN  # a limit for another kind of quantity


def test_mixed_units_are_judged_each_in_its_own_limit() -> None:
    chosen = policy(
        limit("resource_usage", "R1", "h", "0.5"), limit("resource_usage", "R2", "kg", "0.001")
    )
    deviations = [
        ("resource_usage", "R1", "h", Fraction(1, 10)),
        ("resource_usage", "R2", "kg", Fraction(1, 100)),
    ]
    got = assess(chosen, deviations, units_validated=True)  # type: ignore[arg-type]
    assert [d.judgement for d in got.deviations] == [
        BusinessStatus.WITHIN_BUSINESS_LIMITS,
        BusinessStatus.EXCEEDS_BUSINESS_LIMIT,
    ]
    assert got.status is BusinessStatus.EXCEEDS_BUSINESS_LIMIT and "kg" in got.reason


def test_no_deviation_needs_no_limit() -> None:
    got = assess(None, [], units_validated=False)
    assert got.status is BusinessStatus.NO_NUMERICAL_DEVIATION


@pytest.mark.parametrize("other", ["0.001", "5"])
def test_two_limits_for_one_quantity_are_a_conflict_never_a_choice(other: str) -> None:
    with pytest.raises(ValidationError, match="CONFLICTING_LIMITS"):
        policy(
            limit("resource_usage", "R1", "h", "0.001"), limit("resource_usage", "R1", "h", other)
        )


@pytest.mark.parametrize("bad", ["-1", "NaN", "Infinity"])
def test_a_limit_must_be_a_finite_non_negative_number(bad: str) -> None:
    with pytest.raises(ValidationError):
        limit("resource_usage", "R1", "h", bad)


def test_a_decision_request_cannot_supply_its_own_limits(tmp_path: Path) -> None:
    from qorvexa.industrial.decision_intelligence.models import DecisionConfig

    service = sessions(
        tmp_path / "g.db", business_policies=by_tenant(policy(require_known_limits=True))
    )
    service.create(PLANNER, SID, "[SYNTHETIC] own limits")
    for key, value in THIRDS.items():
        service.assert_fact(PLANNER, SID, key, value)
    generous = DecisionConfig(business_policy=policy(*THIRDS_LIMITS))
    brief = service.run_decision(PLANNER, SID, [], config=generous)
    assert brief.recommendation.status.value == "NO_VERIFIED_RECOMMENDATION"


def test_the_strict_default_still_refuses_missing_units(tmp_path: Path) -> None:
    from tests.test_formulation import FACTS

    with pytest.raises(Exception, match="UNIT_EVIDENCE_MISSING"):
        decided(tmp_path / "g.db", dict(FACTS), policy=AdmissionPolicy.STRICT)


# ------------------------------------------------------------------ NR-P2-1
def test_admission_verifies_each_scenario_exactly_once(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls: list[str] = []
    original = recheck_module._judge

    def counting(model: Any, result: Any, verification_policy: Any) -> Any:
        calls.append(model.model_sha256)
        return original(model, result, verification_policy)

    monkeypatch.setattr(recheck_module, "_judge", counting)
    _, brief = decided(tmp_path / "g.db")
    assert sorted(calls) == sorted(e.model_sha256 for e in brief.evidence)
    assert len(calls) == 2
