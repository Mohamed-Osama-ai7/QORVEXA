"""Compatibility re-export: this module moved to ``qorvexa.problem_ir.raw_ingress``.

The Canonical Problem IR does not depend on any solver engine, so it lives outside the Solver
Fabric. Existing imports from this path keep working and get the very same objects.
"""

from qorvexa.problem_ir.raw_ingress import (
    ALIAS_COLLISION as ALIAS_COLLISION,
)
from qorvexa.problem_ir.raw_ingress import (
    ARRAY_TOO_LONG as ARRAY_TOO_LONG,
)
from qorvexa.problem_ir.raw_ingress import (
    DEFAULT_INGRESS_LIMITS as DEFAULT_INGRESS_LIMITS,
)
from qorvexa.problem_ir.raw_ingress import (
    DUPLICATE_KEY as DUPLICATE_KEY,
)
from qorvexa.problem_ir.raw_ingress import (
    INPUT_TOO_LARGE as INPUT_TOO_LARGE,
)
from qorvexa.problem_ir.raw_ingress import (
    INTEGER_TOO_LARGE as INTEGER_TOO_LARGE,
)
from qorvexa.problem_ir.raw_ingress import (
    INVALID_ENCODING as INVALID_ENCODING,
)
from qorvexa.problem_ir.raw_ingress import (
    INVALID_JSON as INVALID_JSON,
)
from qorvexa.problem_ir.raw_ingress import (
    M1_VALIDATION_FAILED as M1_VALIDATION_FAILED,
)
from qorvexa.problem_ir.raw_ingress import (
    MAX_EXACT_FLOAT_INT as MAX_EXACT_FLOAT_INT,
)
from qorvexa.problem_ir.raw_ingress import (
    NESTING_TOO_DEEP as NESTING_TOO_DEEP,
)
from qorvexa.problem_ir.raw_ingress import (
    NON_FINITE_NUMBER as NON_FINITE_NUMBER,
)
from qorvexa.problem_ir.raw_ingress import (
    NON_OBJECT_ROOT as NON_OBJECT_ROOT,
)
from qorvexa.problem_ir.raw_ingress import (
    NUMBER_NOT_EXACT_IN_M1 as NUMBER_NOT_EXACT_IN_M1,
)
from qorvexa.problem_ir.raw_ingress import (
    NUMBER_OVERFLOW as NUMBER_OVERFLOW,
)
from qorvexa.problem_ir.raw_ingress import (
    NUMBER_UNDERFLOW as NUMBER_UNDERFLOW,
)
from qorvexa.problem_ir.raw_ingress import (
    OBJECT_TOO_WIDE as OBJECT_TOO_WIDE,
)
from qorvexa.problem_ir.raw_ingress import (
    STRING_TOO_LONG as STRING_TOO_LONG,
)
from qorvexa.problem_ir.raw_ingress import (
    TOO_MANY_NODES as TOO_MANY_NODES,
)
from qorvexa.problem_ir.raw_ingress import (
    TYPE_MISMATCH as TYPE_MISMATCH,
)
from qorvexa.problem_ir.raw_ingress import (
    UNKNOWN_FIELD as UNKNOWN_FIELD,
)
from qorvexa.problem_ir.raw_ingress import (
    UNKNOWN_NODE_TYPE as UNKNOWN_NODE_TYPE,
)
from qorvexa.problem_ir.raw_ingress import (
    UNPAIRED_SURROGATE as UNPAIRED_SURROGATE,
)
from qorvexa.problem_ir.raw_ingress import (
    VERIFICATION_FLAG_NOT_TRUSTED as VERIFICATION_FLAG_NOT_TRUSTED,
)
from qorvexa.problem_ir.raw_ingress import (
    RawIngressError as RawIngressError,
)
from qorvexa.problem_ir.raw_ingress import (
    RawIngressLimits as RawIngressLimits,
)
from qorvexa.problem_ir.raw_ingress import (
    parse_problem_spec_json as parse_problem_spec_json,
)
from qorvexa.problem_ir.raw_ingress import (
    scan_problem_spec_json as scan_problem_spec_json,
)
