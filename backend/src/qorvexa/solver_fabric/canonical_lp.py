"""Compatibility re-export: this module moved to ``qorvexa.problem_ir.canonical_lp``.

The Canonical Problem IR does not depend on any solver engine, so it lives outside the Solver
Fabric. Existing imports from this path keep working and get the very same objects.
"""

from qorvexa.problem_ir.canonical_lp import (
    BINARY_BOUNDS_INVALID as BINARY_BOUNDS_INVALID,
)
from qorvexa.problem_ir.canonical_lp import (
    BLANK_ID as BLANK_ID,
)
from qorvexa.problem_ir.canonical_lp import (
    COEFFICIENT_OVERFLOW as COEFFICIENT_OVERFLOW,
)
from qorvexa.problem_ir.canonical_lp import (
    COEFFICIENT_UNDERFLOW as COEFFICIENT_UNDERFLOW,
)
from qorvexa.problem_ir.canonical_lp import (
    COMPILER_VERSION as COMPILER_VERSION,
)
from qorvexa.problem_ir.canonical_lp import (
    DUPLICATE_ROW as DUPLICATE_ROW,
)
from qorvexa.problem_ir.canonical_lp import (
    DUPLICATE_VARIABLE as DUPLICATE_VARIABLE,
)
from qorvexa.problem_ir.canonical_lp import (
    INTEGER_BOUND_NOT_INTEGRAL as INTEGER_BOUND_NOT_INTEGRAL,
)
from qorvexa.problem_ir.canonical_lp import (
    INVALID_VARIABLE_TYPE as INVALID_VARIABLE_TYPE,
)
from qorvexa.problem_ir.canonical_lp import (
    IR_FORMAT as IR_FORMAT,
)
from qorvexa.problem_ir.canonical_lp import (
    MAX_DIAGNOSTICS as MAX_DIAGNOSTICS,
)
from qorvexa.problem_ir.canonical_lp import (
    MIP_IR_TAG as MIP_IR_TAG,
)
from qorvexa.problem_ir.canonical_lp import (
    MODEL_FORMAT as MODEL_FORMAT,
)
from qorvexa.problem_ir.canonical_lp import (
    MODEL_TOO_LARGE as MODEL_TOO_LARGE,
)
from qorvexa.problem_ir.canonical_lp import (
    ROW_BOUND_CONTRADICTION as ROW_BOUND_CONTRADICTION,
)
from qorvexa.problem_ir.canonical_lp import (
    UNKNOWN_VARIABLE as UNKNOWN_VARIABLE,
)
from qorvexa.problem_ir.canonical_lp import (
    VALUE_TOO_LARGE as VALUE_TOO_LARGE,
)
from qorvexa.problem_ir.canonical_lp import (
    VAR_TYPES as VAR_TYPES,
)
from qorvexa.problem_ir.canonical_lp import (
    VARIABLE_BOUND_CONTRADICTION as VARIABLE_BOUND_CONTRADICTION,
)
from qorvexa.problem_ir.canonical_lp import (
    CanonicalLPError as CanonicalLPError,
)
from qorvexa.problem_ir.canonical_lp import (
    CanonicalRangedLP as CanonicalRangedLP,
)
from qorvexa.problem_ir.canonical_lp import (
    ColumnSpec as ColumnSpec,
)
from qorvexa.problem_ir.canonical_lp import (
    LoweredLP as LoweredLP,
)
from qorvexa.problem_ir.canonical_lp import (
    LoweringDiagnostic as LoweringDiagnostic,
)
from qorvexa.problem_ir.canonical_lp import (
    LoweringReport as LoweringReport,
)
from qorvexa.problem_ir.canonical_lp import (
    ModelLimits as ModelLimits,
)
from qorvexa.problem_ir.canonical_lp import (
    RowSpec as RowSpec,
)
from qorvexa.problem_ir.canonical_lp import (
    VarType as VarType,
)
from qorvexa.problem_ir.canonical_lp import (
    build_canonical_lp as build_canonical_lp,
)
from qorvexa.problem_ir.canonical_lp import (
    lower_ranged_lp as lower_ranged_lp,
)
from qorvexa.problem_ir.canonical_lp import (
    normalize_var_types as normalize_var_types,
)
from qorvexa.problem_ir.exact import (
    DEFAULT_MAX_RATIONAL_BITS as DEFAULT_MAX_RATIONAL_BITS,  # reachable here before
)
