"""Compatibility re-export: this module moved to ``qorvexa.problem_ir.lp_intake``.

The Canonical Problem IR does not depend on any solver engine, so it lives outside the Solver
Fabric. Existing imports from this path keep working and get the very same objects.
"""

from qorvexa.problem_ir.exact import (
    BOUND_CONTRADICTION_EXACT as BOUND_CONTRADICTION_EXACT,  # reachable here before
)
from qorvexa.problem_ir.lp_intake import (
    BINARY_BOUNDS_INVALID as BINARY_BOUNDS_INVALID,
)
from qorvexa.problem_ir.lp_intake import (
    BLANK_ID as BLANK_ID,
)
from qorvexa.problem_ir.lp_intake import (
    CONSTRAINT_BOUND_FIELDS as CONSTRAINT_BOUND_FIELDS,
)
from qorvexa.problem_ir.lp_intake import (
    CONSTRAINT_MISSING_AST as CONSTRAINT_MISSING_AST,
)
from qorvexa.problem_ir.lp_intake import (
    DISCRETE_VALUES_NOT_ALLOWED as DISCRETE_VALUES_NOT_ALLOWED,
)
from qorvexa.problem_ir.lp_intake import (
    DUPLICATE_ID as DUPLICATE_ID,
)
from qorvexa.problem_ir.lp_intake import (
    HARDNESS_UNSUPPORTED as HARDNESS_UNSUPPORTED,
)
from qorvexa.problem_ir.lp_intake import (
    INTEGER_BOUND_NOT_INTEGRAL as INTEGER_BOUND_NOT_INTEGRAL,
)
from qorvexa.problem_ir.lp_intake import (
    MILP_WITHOUT_INTEGER_VARIABLES as MILP_WITHOUT_INTEGER_VARIABLES,
)
from qorvexa.problem_ir.lp_intake import (
    MULTI_OBJECTIVE_UNSUPPORTED as MULTI_OBJECTIVE_UNSUPPORTED,
)
from qorvexa.problem_ir.lp_intake import (
    OBJECTIVE_COUNT as OBJECTIVE_COUNT,
)
from qorvexa.problem_ir.lp_intake import (
    OBJECTIVE_MISSING_AST as OBJECTIVE_MISSING_AST,
)
from qorvexa.problem_ir.lp_intake import (
    PROBLEM_TYPE_UNSUPPORTED as PROBLEM_TYPE_UNSUPPORTED,
)
from qorvexa.problem_ir.lp_intake import (
    RELATION_UNSUPPORTED as RELATION_UNSUPPORTED,
)
from qorvexa.problem_ir.lp_intake import (
    SUPPORTED_DOMAINS as SUPPORTED_DOMAINS,
)
from qorvexa.problem_ir.lp_intake import (
    SUPPORTED_PROBLEM_TYPES as SUPPORTED_PROBLEM_TYPES,
)
from qorvexa.problem_ir.lp_intake import (
    SUPPORTED_RELATIONS as SUPPORTED_RELATIONS,
)
from qorvexa.problem_ir.lp_intake import (
    TOO_MANY_CONSTRAINTS as TOO_MANY_CONSTRAINTS,
)
from qorvexa.problem_ir.lp_intake import (
    TOO_MANY_VARIABLES as TOO_MANY_VARIABLES,
)
from qorvexa.problem_ir.lp_intake import (
    VARIABLE_DOMAIN_UNSUPPORTED as VARIABLE_DOMAIN_UNSUPPORTED,
)
from qorvexa.problem_ir.lp_intake import (
    VERIFICATION_FLAG_NOT_TRUSTED as VERIFICATION_FLAG_NOT_TRUSTED,
)
from qorvexa.problem_ir.lp_intake import (
    DerivedConstraint as DerivedConstraint,
)
from qorvexa.problem_ir.lp_intake import (
    DerivedObjective as DerivedObjective,
)
from qorvexa.problem_ir.lp_intake import (
    DerivedProblem as DerivedProblem,
)
from qorvexa.problem_ir.lp_intake import (
    IntakeBoundContradictionError as IntakeBoundContradictionError,
)
from qorvexa.problem_ir.lp_intake import (
    IntakeError as IntakeError,
)
from qorvexa.problem_ir.lp_intake import (
    IntakeLimits as IntakeLimits,
)
from qorvexa.problem_ir.lp_intake import (
    VariableBounds as VariableBounds,
)
from qorvexa.problem_ir.lp_intake import (
    derive_problem_forms as derive_problem_forms,
)
from qorvexa.problem_ir.lp_intake import (
    validate_lp_problem as validate_lp_problem,
)
