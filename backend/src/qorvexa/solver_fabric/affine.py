"""Compatibility re-export: this module moved to ``qorvexa.problem_ir.affine``.

The Canonical Problem IR does not depend on any solver engine, so it lives outside the Solver
Fabric. Existing imports from this path keep working and get the very same objects.
"""

from qorvexa.problem_ir.affine import (
    DEFAULT_LIMITS as DEFAULT_LIMITS,
)
from qorvexa.problem_ir.affine import (
    MAX_VARIABLE_ID_CHARS as MAX_VARIABLE_ID_CHARS,
)
from qorvexa.problem_ir.affine import (
    AffineEvaluationError as AffineEvaluationError,
)
from qorvexa.problem_ir.affine import (
    AffineForm as AffineForm,
)
from qorvexa.problem_ir.affine import (
    AffineLimits as AffineLimits,
)
from qorvexa.problem_ir.affine import (
    ContinuousVariableOnlyError as ContinuousVariableOnlyError,
)
from qorvexa.problem_ir.affine import (
    CyclicExpressionError as CyclicExpressionError,
)
from qorvexa.problem_ir.affine import (
    DivisionByZeroError as DivisionByZeroError,
)
from qorvexa.problem_ir.affine import (
    ExpressionDepthExceededError as ExpressionDepthExceededError,
)
from qorvexa.problem_ir.affine import (
    NonlinearMultiplicationError as NonlinearMultiplicationError,
)
from qorvexa.problem_ir.affine import (
    NonlinearOperatorError as NonlinearOperatorError,
)
from qorvexa.problem_ir.affine import (
    ResourceLimitExceededError as ResourceLimitExceededError,
)
from qorvexa.problem_ir.affine import (
    UnsupportedLiteralError as UnsupportedLiteralError,
)
from qorvexa.problem_ir.affine import (
    UnsupportedNodeError as UnsupportedNodeError,
)
from qorvexa.problem_ir.affine import (
    UnsupportedOperatorError as UnsupportedOperatorError,
)
from qorvexa.problem_ir.affine import (
    UnsupportedParameterRefError as UnsupportedParameterRefError,
)
from qorvexa.problem_ir.affine import (
    VariableDivisorError as VariableDivisorError,
)
from qorvexa.problem_ir.affine import (
    evaluate_affine_expression as evaluate_affine_expression,
)
from qorvexa.problem_ir.exact import (
    DEFAULT_MAX_RATIONAL_BITS as DEFAULT_MAX_RATIONAL_BITS,  # reachable here before
)
