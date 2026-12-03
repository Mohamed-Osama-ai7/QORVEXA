"""Compatibility re-export: this module moved to ``qorvexa.problem_ir.exact``.

The Canonical Problem IR does not depend on any solver engine, so it lives outside the Solver
Fabric. Existing imports from this path keep working and get the very same objects.
"""

from qorvexa.problem_ir.exact import (
    BOUND_CONTRADICTION_EXACT as BOUND_CONTRADICTION_EXACT,
)
from qorvexa.problem_ir.exact import (
    CANONICALIZED_INPUT_VALUES as CANONICALIZED_INPUT_VALUES,
)
from qorvexa.problem_ir.exact import (
    DEFAULT_MAX_RATIONAL_BITS as DEFAULT_MAX_RATIONAL_BITS,
)
from qorvexa.problem_ir.exact import (
    Binary64Rounded as Binary64Rounded,
)
from qorvexa.problem_ir.exact import (
    BoundContradictionError as BoundContradictionError,
)
from qorvexa.problem_ir.exact import (
    BoundKind as BoundKind,
)
from qorvexa.problem_ir.exact import (
    CoefficientOverflowError as CoefficientOverflowError,
)
from qorvexa.problem_ir.exact import (
    CoefficientUnderflowError as CoefficientUnderflowError,
)
from qorvexa.problem_ir.exact import (
    ExactResourceError as ExactResourceError,
)
from qorvexa.problem_ir.exact import (
    ExtendedValue as ExtendedValue,
)
from qorvexa.problem_ir.exact import (
    Interval as Interval,
)
from qorvexa.problem_ir.exact import (
    IntervalEndpoint as IntervalEndpoint,
)
from qorvexa.problem_ir.exact import (
    SupportValue as SupportValue,
)
from qorvexa.problem_ir.exact import (
    check_rational_size as check_rational_size,
)
from qorvexa.problem_ir.exact import (
    evaluate_infimum_support as evaluate_infimum_support,
)
from qorvexa.problem_ir.exact import (
    evaluate_support_function as evaluate_support_function,
)
from qorvexa.problem_ir.exact import (
    is_subnormal_binary64 as is_subnormal_binary64,
)
from qorvexa.problem_ir.exact import (
    lower_to_binary64 as lower_to_binary64,
)
from qorvexa.problem_ir.exact import (
    rational_bit_length as rational_bit_length,
)
from qorvexa.problem_ir.exact import (
    to_binary64 as to_binary64,
)
from qorvexa.problem_ir.exact import (
    to_fraction as to_fraction,
)
