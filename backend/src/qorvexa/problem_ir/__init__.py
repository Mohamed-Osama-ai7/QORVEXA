"""Canonical Problem IR: strict ingress, exact derivation, canonical ranged-LP form and lowering.

Solver-independent. It may import only ``qorvexa.contracts`` (enforced by the ``problem-ir-leaf``
rule in ``tools/architecture_rules.toml``) and no solver library. Domain packages use it to parse a
compiled problem and to compute its canonical model hash; the Solver Fabric builds on it.

Import from the submodules (``raw_ingress``, ``lp_intake``, ``affine``, ``exact``, ``encoding_a``,
``canonical_lp``).
"""
