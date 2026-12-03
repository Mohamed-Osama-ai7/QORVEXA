"""Compatibility re-export: this module moved to ``qorvexa.problem_ir.encoding_a``.

The Canonical Problem IR does not depend on any solver engine, so it lives outside the Solver
Fabric. Existing imports from this path keep working and get the very same objects.
"""

from qorvexa.problem_ir.encoding_a import (
    BOUND_AMBIGUOUS as BOUND_AMBIGUOUS,
)
from qorvexa.problem_ir.encoding_a import (
    BOUND_MISSING as BOUND_MISSING,
)
from qorvexa.problem_ir.encoding_a import (
    COMPARISON_NODE_UNSUPPORTED as COMPARISON_NODE_UNSUPPORTED,
)
from qorvexa.problem_ir.encoding_a import (
    EXPRESSION_MISSING as EXPRESSION_MISSING,
)
from qorvexa.problem_ir.encoding_a import (
    RANGE_INVERTED as RANGE_INVERTED,
)
from qorvexa.problem_ir.encoding_a import (
    RELATION_NOT_SUPPORTED as RELATION_NOT_SUPPORTED,
)
from qorvexa.problem_ir.encoding_a import (
    STRICT_INEQUALITY_UNSUPPORTED as STRICT_INEQUALITY_UNSUPPORTED,
)
from qorvexa.problem_ir.encoding_a import (
    NormalizationError as NormalizationError,
)
from qorvexa.problem_ir.encoding_a import (
    build_model_from_derived as build_model_from_derived,
)
from qorvexa.problem_ir.encoding_a import (
    normalize_constraint as normalize_constraint,
)
