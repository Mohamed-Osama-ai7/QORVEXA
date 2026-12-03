"""Compatibility re-export: the exact verifier moved to ``qorvexa.verification.verifier``.

Independent verification has no solver dependency, so it lives outside the Solver Fabric. Existing
imports from this path keep working and get the very same objects.
"""

from qorvexa.problem_ir.canonical_lp import (
    CanonicalRangedLP as CanonicalRangedLP,
)  # reachable here before
from qorvexa.problem_ir.canonical_lp import LoweredLP as LoweredLP  # reachable here before
from qorvexa.problem_ir.canonical_lp import (
    LoweringReport as LoweringReport,
)  # reachable here before
from qorvexa.verification.verifier import (
    GAP_POLICY_ID as GAP_POLICY_ID,
)
from qorvexa.verification.verifier import (
    VERIFIER_VERSION as VERIFIER_VERSION,
)
from qorvexa.verification.verifier import (
    FarkasVerdict as FarkasVerdict,
)
from qorvexa.verification.verifier import (
    GapVerdict as GapVerdict,
)
from qorvexa.verification.verifier import (
    LoweringCheck as LoweringCheck,
)
from qorvexa.verification.verifier import (
    PrimalCheck as PrimalCheck,
)
from qorvexa.verification.verifier import (
    UnboundedVerdict as UnboundedVerdict,
)
from qorvexa.verification.verifier import (
    VerificationPolicy as VerificationPolicy,
)
from qorvexa.verification.verifier import (
    anchor_candidates as anchor_candidates,
)
from qorvexa.verification.verifier import (
    check_primal as check_primal,
)
from qorvexa.verification.verifier import (
    dual_bound_min_form as dual_bound_min_form,
)
from qorvexa.verification.verifier import (
    evaluate_gap as evaluate_gap,
)
from qorvexa.verification.verifier import (
    exact_vector as exact_vector,
)
from qorvexa.verification.verifier import (
    farkas_value as farkas_value,
)
from qorvexa.verification.verifier import (
    find_interval_conflict as find_interval_conflict,
)
from qorvexa.verification.verifier import (
    map_vector as map_vector,
)
from qorvexa.verification.verifier import (
    repair_dual as repair_dual,
)
from qorvexa.verification.verifier import (
    safe_float as safe_float,
)
from qorvexa.verification.verifier import (
    to_original_sense as to_original_sense,
)
from qorvexa.verification.verifier import (
    trivial_anchor_candidates as trivial_anchor_candidates,
)
from qorvexa.verification.verifier import (
    vector_variants as vector_variants,
)
from qorvexa.verification.verifier import (
    verify_farkas as verify_farkas,
)
from qorvexa.verification.verifier import (
    verify_lowering as verify_lowering,
)
from qorvexa.verification.verifier import (
    verify_unbounded as verify_unbounded,
)
