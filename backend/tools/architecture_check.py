"""Architecture dependency check for the ``qorvexa`` package (stdlib only, deterministic).

What it checks
--------------
* **Cycles** between *units*. A unit is a top-level package or module of ``qorvexa`` (``api``,
  ``auth``, ``config``, ...); packages listed in ``split_packages`` of the rules file
  (``industrial``) are split one level further (``industrial.ontology``) because they hold several
  bounded contexts.
* **Rules** from ``architecture_rules.toml``: allowed-import lists, forbidden importers, forbidden
  edges and forbidden third-party libraries per unit.

Every ``import`` statement counts: module level, inside functions (a lazy import is still a
dependency) and under ``if TYPE_CHECKING`` (still a static dependency). Resolution handles
``import qorvexa.x``, ``from qorvexa.x import y``, ``from qorvexa import x`` and relative imports.

Baseline
--------
``architecture_baseline.toml`` lists *known* violations, each with a reason. Known violations are
always printed, never hidden. The check **fails** on a violation that is not in the baseline *and*
on a baseline entry that no longer occurs (so the baseline can only shrink on purpose).

Exit codes: 0 clean, 1 new or stale violations, 2 usage or configuration error.

Usage (from ``backend/``)::

    python tools/architecture_check.py                 # check src/qorvexa
    python tools/architecture_check.py --graph         # also print the unit dependency graph
    python tools/architecture_check.py --format json   # machine-readable
    python tools/architecture_check.py --print-baseline  # entries for the current violations
"""

from __future__ import annotations

import argparse
import ast
import fnmatch
import json
import sys
import tomllib
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Final

PACKAGE: Final = "qorvexa"
ROOT_UNIT: Final = "(package)"  # qorvexa/__init__.py
EXIT_OK: Final = 0
EXIT_VIOLATIONS: Final = 1
EXIT_ERROR: Final = 2
RULE_KINDS: Final = frozenset(
    {"only_allowed_imports", "forbidden_importers", "forbidden_edges", "forbidden_third_party"}
)
CYCLE_RULE: Final = "cycle"
EVIDENCE_SHOWN: Final = 3  # evidence lines printed per violation in text mode (JSON has all)


class ConfigError(Exception):
    """Rules, baseline or source tree cannot be used."""


# --------------------------------------------------------------------------- data model
@dataclass(frozen=True, order=True)
class Evidence:
    file: str  # posix path relative to the package root
    line: int
    target: str  # the imported module as written (absolute form)
    kind: str  # module | function | type_checking

    def text(self) -> str:
        return f"{self.file}:{self.line} -> {self.target} [{self.kind}]"


@dataclass(frozen=True)
class Violation:
    rule: str
    source: str
    target: str
    evidence: tuple[Evidence, ...] = ()

    @property
    def key(self) -> tuple[str, str, str]:
        return (self.rule, self.source, self.target)


@dataclass(frozen=True)
class Rule:
    id: str
    kind: str
    description: str
    params: Mapping[str, Any]


@dataclass(frozen=True)
class BaselineEntry:
    rule: str
    source: str
    target: str
    reason: str
    tracks: str = ""

    @property
    def key(self) -> tuple[str, str, str]:
        return (self.rule, self.source, self.target)


@dataclass
class Graph:
    units: set[str] = field(default_factory=set)
    edges: dict[tuple[str, str], list[Evidence]] = field(default_factory=dict)
    third_party: dict[tuple[str, str], list[Evidence]] = field(default_factory=dict)

    def adjacency(self) -> dict[str, list[str]]:
        adj: dict[str, set[str]] = {u: set() for u in self.units}
        for src, dst in self.edges:
            adj[src].add(dst)
        return {u: sorted(v) for u, v in sorted(adj.items())}


@dataclass(frozen=True)
class Report:
    graph: Graph
    cycles: tuple[tuple[str, ...], ...]
    new: tuple[Violation, ...]
    known: tuple[tuple[Violation, BaselineEntry], ...]
    stale: tuple[BaselineEntry, ...]

    @property
    def exit_code(self) -> int:
        return EXIT_VIOLATIONS if (self.new or self.stale) else EXIT_OK


# --------------------------------------------------------------------------- unit resolution
def unit_of_path(rel: Path, split: frozenset[str]) -> str:
    """Unit that owns a source file (``rel`` is relative to the package root)."""
    parts = rel.parts
    if len(parts) == 1:
        return ROOT_UNIT if parts[0] == "__init__.py" else Path(parts[0]).stem
    if parts[0] in split and len(parts) > 2:
        return f"{parts[0]}.{parts[1]}"
    return parts[0]


def _resolve_module(module_parts: Sequence[str], units: set[str], split: frozenset[str]) -> str:
    """Unit for an absolute module path below ``qorvexa`` (``module_parts`` omits ``qorvexa``)."""
    if not module_parts:
        return ROOT_UNIT
    head = module_parts[0]
    if head in split and len(module_parts) > 1:
        sub = f"{head}.{module_parts[1]}"
        if sub in units:
            return sub
    return head


def _targets_of(
    node: ast.Import | ast.ImportFrom,
    pkg_parts: Sequence[str],
    units: set[str],
    split: frozenset[str],
) -> list[tuple[str, str]]:
    """(unit, module as written) pairs for an import node; third-party gives ``("", name)``."""
    out: list[tuple[str, str]] = []
    if isinstance(node, ast.Import):
        for alias in node.names:
            parts = alias.name.split(".")
            if parts[0] == PACKAGE:
                out.append((_resolve_module(parts[1:], units, split), alias.name))
            else:
                out.append(("", alias.name))
        return out
    if node.level:  # relative import: resolve against the importing file's package
        keep = len(pkg_parts) - (node.level - 1)
        if keep < 0:
            return out
        base = list(pkg_parts[:keep])
        absolute = [PACKAGE, *base, *(node.module.split(".") if node.module else [])]
    else:
        absolute = node.module.split(".") if node.module else []
    if not absolute or absolute[0] != PACKAGE:
        if absolute:
            out.append(("", ".".join(absolute)))
        return out
    below = absolute[1:]
    if not below:  # ``from qorvexa import x``: x is a unit, or a symbol of the package root
        return [
            (alias.name if alias.name in units else ROOT_UNIT, f"{PACKAGE}.{alias.name}")
            for alias in node.names
        ]
    base_unit = _resolve_module(below, units, split)
    written = ".".join([PACKAGE, *below])
    for alias in node.names:
        unit = base_unit
        if len(below) == 1 and below[0] in split and f"{below[0]}.{alias.name}" in units:
            unit = f"{below[0]}.{alias.name}"  # ``from qorvexa.industrial import ontology``
        out.append((unit, written))
    return out


class _Collector(ast.NodeVisitor):
    def __init__(self) -> None:
        self.found: list[tuple[ast.Import | ast.ImportFrom, str]] = []
        self._ctx = "module"

    def _nested(self, node: ast.AST, ctx: str) -> None:
        previous, self._ctx = self._ctx, ctx
        self.generic_visit(node)
        self._ctx = previous

    def visit_FunctionDef(self, node: ast.FunctionDef) -> None:
        self._nested(node, "function")

    def visit_AsyncFunctionDef(self, node: ast.AsyncFunctionDef) -> None:
        self._nested(node, "function")

    def visit_If(self, node: ast.If) -> None:
        test = node.test
        guarded = (isinstance(test, ast.Name) and test.id == "TYPE_CHECKING") or (
            isinstance(test, ast.Attribute) and test.attr == "TYPE_CHECKING"
        )
        if guarded and self._ctx == "module":
            for child in node.body:
                previous, self._ctx = self._ctx, "type_checking"
                self.visit(child)
                self._ctx = previous
            for child in node.orelse:
                self.visit(child)
        else:
            self.generic_visit(node)

    def visit_Import(self, node: ast.Import) -> None:
        self.found.append((node, self._ctx))

    def visit_ImportFrom(self, node: ast.ImportFrom) -> None:
        self.found.append((node, self._ctx))


def build_graph(root: Path, split: frozenset[str]) -> Graph:
    """Scan every ``*.py`` below ``root`` (the ``qorvexa`` package directory)."""
    if not root.is_dir():
        raise ConfigError(f"source root not found: {root}")
    files = sorted(p for p in root.rglob("*.py") if "__pycache__" not in p.parts)
    if not files:
        raise ConfigError(f"no Python files under {root}")
    graph = Graph()
    for path in files:
        graph.units.add(unit_of_path(path.relative_to(root), split))
    stdlib = set(sys.stdlib_module_names) | {"__future__"}
    for path in files:
        rel = path.relative_to(root)
        unit = unit_of_path(rel, split)
        try:
            tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        except SyntaxError as exc:
            raise ConfigError(
                f"cannot parse {rel.as_posix()}: {exc.msg} (line {exc.lineno})"
            ) from exc
        collector = _Collector()
        collector.visit(tree)
        pkg_parts = rel.parts[:-1]
        for node, kind in collector.found:
            for target_unit, written in _targets_of(node, pkg_parts, graph.units, split):
                ev = Evidence(rel.as_posix(), node.lineno, written, kind)
                if target_unit:
                    if target_unit != unit:
                        graph.edges.setdefault((unit, target_unit), []).append(ev)
                else:
                    lib = written.split(".")[0]
                    if lib not in stdlib:
                        graph.third_party.setdefault((unit, lib), []).append(ev)
    for evs in (*graph.edges.values(), *graph.third_party.values()):
        evs.sort()
    return graph


# --------------------------------------------------------------------------- cycles
def find_cycles(adjacency: Mapping[str, Sequence[str]]) -> tuple[tuple[str, ...], ...]:
    """Strongly connected components with more than one unit (Tarjan; deterministic order)."""
    index: dict[str, int] = {}
    low: dict[str, int] = {}
    stack: list[str] = []
    on_stack: set[str] = set()
    result: list[tuple[str, ...]] = []
    counter = 0

    def visit(v: str) -> None:
        nonlocal counter
        index[v] = low[v] = counter
        counter += 1
        stack.append(v)
        on_stack.add(v)
        for w in sorted(adjacency.get(v, ())):
            if w not in index:
                visit(w)
                low[v] = min(low[v], low[w])
            elif w in on_stack:
                low[v] = min(low[v], index[w])
        if low[v] == index[v]:
            component: list[str] = []
            while True:
                w = stack.pop()
                on_stack.discard(w)
                component.append(w)
                if w == v:
                    break
            if len(component) > 1:
                result.append(tuple(sorted(component)))

    for node in sorted(adjacency):
        if node not in index:
            visit(node)
    return tuple(sorted(result))


# --------------------------------------------------------------------------- rules
def _matches(unit: str, patterns: Iterable[str]) -> bool:
    return any(fnmatch.fnmatchcase(unit, p) for p in patterns)


def _str_list(rule: str, params: Mapping[str, Any], name: str) -> list[str]:
    value = params.get(name)
    if not isinstance(value, list) or not all(isinstance(v, str) for v in value):
        raise ConfigError(f"rule {rule!r}: {name!r} must be a list of strings")
    return list(value)


def load_rules(path: Path) -> tuple[frozenset[str], tuple[Rule, ...]]:
    try:
        data = tomllib.loads(path.read_text(encoding="utf-8"))
    except (OSError, tomllib.TOMLDecodeError) as exc:
        raise ConfigError(f"cannot read rules {path}: {exc}") from exc
    split_raw = data.get("split_packages", [])
    if not isinstance(split_raw, list) or not all(isinstance(s, str) for s in split_raw):
        raise ConfigError("'split_packages' must be a list of strings")
    rules: list[Rule] = []
    seen: set[str] = set()
    for raw in data.get("rule", []):
        rid, kind = raw.get("id"), raw.get("kind")
        if not isinstance(rid, str) or not rid or rid == CYCLE_RULE:
            raise ConfigError(f"invalid or reserved rule id: {rid!r}")
        if rid in seen:
            raise ConfigError(f"duplicate rule id: {rid}")
        if kind not in RULE_KINDS:
            raise ConfigError(f"rule {rid!r}: unknown kind {kind!r}")
        description = raw.get("description")
        if not isinstance(description, str) or not description:
            raise ConfigError(f"rule {rid!r}: a description is required")
        required = {
            "only_allowed_imports": ("units", "allowed"),
            "forbidden_importers": ("targets", "allowed_importers"),
            "forbidden_edges": ("sources", "targets"),
            "forbidden_third_party": ("units", "libraries"),
        }[kind]
        for name in required:
            _str_list(rid, raw, name)
        seen.add(rid)
        rules.append(Rule(rid, kind, description, {k: v for k, v in raw.items()}))
    return frozenset(split_raw), tuple(rules)


def load_baseline(path: Path, rule_ids: set[str]) -> tuple[BaselineEntry, ...]:
    try:
        data = tomllib.loads(path.read_text(encoding="utf-8"))
    except (OSError, tomllib.TOMLDecodeError) as exc:
        raise ConfigError(f"cannot read baseline {path}: {exc}") from exc
    entries: list[BaselineEntry] = []
    seen: set[tuple[str, str, str]] = set()
    for raw in data.get("known", []):
        fields = {k: raw.get(k) for k in ("rule", "from", "to", "reason")}
        if not all(isinstance(v, str) and v for k, v in fields.items() if k != "to"):
            raise ConfigError(f"baseline entry needs rule, from and a non-empty reason: {raw!r}")
        rule, source, target = str(fields["rule"]), str(fields["from"]), str(fields["to"] or "")
        if rule != CYCLE_RULE and rule not in rule_ids:
            raise ConfigError(f"baseline entry references unknown rule {rule!r}")
        entry = BaselineEntry(
            rule, source, target, str(fields["reason"]), str(raw.get("tracks", ""))
        )
        if entry.key in seen:
            raise ConfigError(f"duplicate baseline entry: {entry.key}")
        seen.add(entry.key)
        entries.append(entry)
    return tuple(sorted(entries, key=lambda e: e.key))


def evaluate_rules(graph: Graph, rules: Sequence[Rule]) -> list[Violation]:
    found: list[Violation] = []
    for rule in rules:
        p = rule.params
        if rule.kind == "only_allowed_imports":
            units, allowed = _str_list(rule.id, p, "units"), set(_str_list(rule.id, p, "allowed"))
            for (src, dst), ev in sorted(graph.edges.items()):
                if _matches(src, units) and dst not in allowed:
                    found.append(Violation(rule.id, src, dst, tuple(ev)))
        elif rule.kind == "forbidden_importers":
            targets = _str_list(rule.id, p, "targets")
            allowed_importers = set(_str_list(rule.id, p, "allowed_importers"))
            for (src, dst), ev in sorted(graph.edges.items()):
                if _matches(dst, targets) and src not in allowed_importers:
                    found.append(Violation(rule.id, src, dst, tuple(ev)))
        elif rule.kind == "forbidden_edges":
            sources, targets = _str_list(rule.id, p, "sources"), _str_list(rule.id, p, "targets")
            for (src, dst), ev in sorted(graph.edges.items()):
                if _matches(src, sources) and _matches(dst, targets):
                    found.append(Violation(rule.id, src, dst, tuple(ev)))
        else:  # forbidden_third_party
            units, libs = _str_list(rule.id, p, "units"), set(_str_list(rule.id, p, "libraries"))
            for (src, lib), ev in sorted(graph.third_party.items()):
                if _matches(src, units) and lib in libs:
                    found.append(Violation(rule.id, src, lib, tuple(ev)))
    return found


def cycle_violations(graph: Graph, cycles: Sequence[tuple[str, ...]]) -> list[Violation]:
    out: list[Violation] = []
    for members in cycles:
        evidence = tuple(
            ev
            for (src, dst), evs in sorted(graph.edges.items())
            if src in members and dst in members
            for ev in evs
        )
        out.append(Violation(CYCLE_RULE, "+".join(members), "", evidence))
    return out


def analyse(
    root: Path, rules_path: Path, baseline_path: Path | None
) -> tuple[Report, tuple[Rule, ...]]:
    split, rules = load_rules(rules_path)
    graph = build_graph(root, split)
    cycles = find_cycles(graph.adjacency())
    violations = cycle_violations(graph, cycles) + evaluate_rules(graph, rules)
    baseline = (
        load_baseline(baseline_path, {r.id for r in rules}) if baseline_path is not None else ()
    )
    by_key = {b.key: b for b in baseline}
    current = {v.key: v for v in violations}
    new = tuple(sorted((v for k, v in current.items() if k not in by_key), key=lambda v: v.key))
    known = tuple((current[k], by_key[k]) for k in sorted(current) if k in by_key)
    stale = tuple(b for k, b in sorted(by_key.items()) if k not in current)
    return Report(graph, cycles, new, known, stale), rules


# --------------------------------------------------------------------------- output
def _describe(v: Violation) -> str:
    if v.rule == CYCLE_RULE:
        return f"cycle between {', '.join(v.source.split('+'))}"
    return f"{v.source} -> {v.target}"


def render_text(report: Report, rules: Sequence[Rule], graph_detail: bool) -> str:
    rule_text = {r.id: r.description for r in rules}
    rule_text[CYCLE_RULE] = "no import cycles between units"
    lines = [
        f"units: {len(report.graph.units)}  unit edges: {len(report.graph.edges)}  "
        f"import cycles: {len(report.cycles)}",
        "",
    ]
    for title, items in (
        ("NEW violations (not in the baseline)", [(v, None) for v in report.new]),
        ("KNOWN violations (in the baseline, still present)", list(report.known)),
    ):
        lines.append(f"{title}: {len(items)}")
        for v, entry in items:
            lines.append(f"  [{v.rule}] {_describe(v)}")
            lines.append(f"      rule: {rule_text.get(v.rule, '')}")
            if entry is not None:
                tracked = f" (tracked: {entry.tracks})" if entry.tracks else ""
                lines.append(f"      baseline reason: {entry.reason}{tracked}")
            for ev in v.evidence[:EVIDENCE_SHOWN]:
                lines.append(f"      {ev.text()}")
            if len(v.evidence) > EVIDENCE_SHOWN:
                lines.append(f"      ... {len(v.evidence) - EVIDENCE_SHOWN} more")
        lines.append("")
    lines.append(f"STALE baseline entries (no longer occur; remove them): {len(report.stale)}")
    for b in report.stale:
        arrow = f" -> {b.target}" if b.target else ""
        lines.append(f"  [{b.rule}] {b.source}{arrow}")
    lines.append("")
    if graph_detail:
        lines.append("unit dependency graph (unit: imported units)")
        for unit, deps in report.graph.adjacency().items():
            lines.append(f"  {unit}: {', '.join(deps) if deps else '-'}")
        lines.append("")
    lines.append(f"result: {'PASS' if report.exit_code == EXIT_OK else 'FAIL'}")
    return "\n".join(lines) + "\n"


def render_json(report: Report) -> str:
    def viol(v: Violation) -> dict[str, Any]:
        return {
            "rule": v.rule,
            "from": v.source,
            "to": v.target,
            "evidence": [ev.text() for ev in v.evidence],
        }

    doc = {
        "units": sorted(report.graph.units),
        "graph": report.graph.adjacency(),
        "cycles": [list(c) for c in report.cycles],
        "new": [viol(v) for v in report.new],
        "known": [{**viol(v), "reason": b.reason, "tracks": b.tracks} for v, b in report.known],
        "stale": [{"rule": b.rule, "from": b.source, "to": b.target} for b in report.stale],
        "result": "PASS" if report.exit_code == EXIT_OK else "FAIL",
    }
    return json.dumps(doc, indent=2, sort_keys=True) + "\n"


def render_baseline_entries(report: Report) -> str:
    """TOML for every current violation (new and known), to be reviewed and given reasons."""
    current = sorted([*report.new, *(v for v, _ in report.known)], key=lambda v: v.key)
    out = []
    for v in current:
        out.append(
            f'[[known]]\nrule = "{v.rule}"\nfrom = "{v.source}"\nto = "{v.target}"\n'
            'reason = "TODO: justify"\n'
        )
    return "\n".join(out)


# --------------------------------------------------------------------------- cli
def main(argv: Sequence[str] | None = None) -> int:
    here = Path(__file__).resolve().parent
    parser = argparse.ArgumentParser(description="qorvexa architecture dependency check")
    parser.add_argument("--src", type=Path, default=here.parent / "src" / PACKAGE)
    parser.add_argument("--rules", type=Path, default=here / "architecture_rules.toml")
    parser.add_argument("--baseline", type=Path, default=here / "architecture_baseline.toml")
    parser.add_argument("--no-baseline", action="store_true", help="treat every violation as new")
    parser.add_argument("--format", choices=("text", "json"), default="text")
    parser.add_argument("--graph", action="store_true", help="print the unit graph (text format)")
    parser.add_argument("--print-baseline", action="store_true", help="print entries to review")
    args = parser.parse_args(argv)
    use_baseline = not (args.no_baseline or args.print_baseline)  # printing needs no baseline
    try:
        report, rules = analyse(args.src, args.rules, args.baseline if use_baseline else None)
    except ConfigError as exc:
        sys.stderr.write(f"architecture_check: {exc}\n")
        return EXIT_ERROR
    if args.print_baseline:
        sys.stdout.write(render_baseline_entries(report))
        return EXIT_OK
    sys.stdout.write(
        render_json(report) if args.format == "json" else render_text(report, rules, args.graph)
    )
    return report.exit_code


if __name__ == "__main__":
    sys.exit(main())
