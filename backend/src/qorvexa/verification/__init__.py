"""Independent verification: exact, solver-free checks of results against the canonical model.

This unit may import only ``qorvexa.problem_ir`` and ``qorvexa.contracts`` and no solver library
(enforced by ``tools/architecture_rules.toml``). ``verifier`` holds the exact primitives used by the
Solver Fabric while it builds a result; ``recheck`` re-verifies a finished result from nothing but
the canonical model and the raw numbers, for consumers that must not trust whoever produced it.
"""
