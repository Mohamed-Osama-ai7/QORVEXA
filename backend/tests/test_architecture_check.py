"""Tests for tools/architecture_check.py: cycles, imports, rules, baseline, determinism, CLI.

Synthetic ``qorvexa`` package trees are built in ``tmp_path``; the last class checks the *real*
source tree against the committed rules and baseline.
"""

from __future__ import annotations

import json
import textwrap
from pathlib import Path

import pytest
from tools import architecture_check as ac

BACKEND = Path(__file__).resolve().parents[1]

NO_RULES = 'split_packages = ["industrial"]\n'


def make_tree(tmp_path: Path, files: dict[str, str], name: str = "qorvexa") -> Path:
    root = tmp_path / name
    for rel, source in files.items():
        target = root / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(textwrap.dedent(source), encoding="utf-8")
    return root


def write(tmp_path: Path, name: str, text: str) -> Path:
    path = tmp_path / name
    path.write_text(textwrap.dedent(text), encoding="utf-8")
    return path


def graph_of(tmp_path: Path, files: dict[str, str]) -> ac.Graph:
    return ac.build_graph(make_tree(tmp_path, files), frozenset({"industrial"}))


def edges_of(graph: ac.Graph) -> set[tuple[str, str]]:
    return set(graph.edges)


def analyse(
    tmp_path: Path, files: dict[str, str], rules: str = NO_RULES, baseline: str | None = None
) -> ac.Report:
    root = make_tree(tmp_path, files)
    rules_path = write(tmp_path, "rules.toml", rules)
    baseline_path = write(tmp_path, "baseline.toml", baseline) if baseline is not None else None
    report, _ = ac.analyse(root, rules_path, baseline_path)
    return report


# ============================================================================ units
class TestUnits:
    @pytest.mark.parametrize(
        ("path", "unit"),
        [
            ("config.py", "config"),
            ("__init__.py", "(package)"),
            ("api/app.py", "api"),
            ("api/sub/deep.py", "api"),
            ("industrial/ontology/model.py", "industrial.ontology"),
            ("industrial/ontology/sub/x.py", "industrial.ontology"),
            ("industrial/__init__.py", "industrial"),
            ("industrial/helper.py", "industrial"),
        ],
    )
    def test_unit_of_path(self, path: str, unit: str) -> None:
        assert ac.unit_of_path(Path(path), frozenset({"industrial"})) == unit


# ============================================================================ cycles
class TestCycles:
    def test_two_unit_cycle_is_found(self, tmp_path: Path) -> None:
        g = graph_of(tmp_path, {"a/x.py": "import qorvexa.b", "b/y.py": "import qorvexa.a"})
        assert ac.find_cycles(g.adjacency()) == (("a", "b"),)

    def test_three_unit_cycle_members_are_sorted(self, tmp_path: Path) -> None:
        g = graph_of(
            tmp_path,
            {
                "c/x.py": "import qorvexa.a",
                "a/x.py": "import qorvexa.b",
                "b/x.py": "import qorvexa.c",
            },
        )
        assert ac.find_cycles(g.adjacency()) == (("a", "b", "c"),)

    def test_independent_cycles_are_reported_separately(self, tmp_path: Path) -> None:
        g = graph_of(
            tmp_path,
            {
                "a/x.py": "import qorvexa.b",
                "b/x.py": "import qorvexa.a",
                "c/x.py": "import qorvexa.d",
                "d/x.py": "import qorvexa.c",
                "e/x.py": "import qorvexa.a",  # depends on a cycle but is not part of it
            },
        )
        assert ac.find_cycles(g.adjacency()) == (("a", "b"), ("c", "d"))

    def test_dag_and_diamond_have_no_cycle(self, tmp_path: Path) -> None:
        g = graph_of(
            tmp_path,
            {
                "top/x.py": "import qorvexa.left\nimport qorvexa.right",
                "left/x.py": "import qorvexa.base",
                "right/x.py": "import qorvexa.base",
                "base/x.py": "import os",
            },
        )
        assert ac.find_cycles(g.adjacency()) == ()

    def test_imports_between_files_of_one_unit_are_not_edges_or_cycles(
        self, tmp_path: Path
    ) -> None:
        g = graph_of(
            tmp_path,
            {
                "a/one.py": "from qorvexa.a import two",
                "a/two.py": "from qorvexa.a.one import thing",
                "b/x.py": "import qorvexa.a",
            },
        )
        assert edges_of(g) == {("b", "a")}
        assert ac.find_cycles(g.adjacency()) == ()

    def test_cycle_through_a_root_module_is_found(self, tmp_path: Path) -> None:
        g = graph_of(
            tmp_path, {"config.py": "from qorvexa.a import x", "a/x.py": "import qorvexa.config"}
        )
        assert ac.find_cycles(g.adjacency()) == (("a", "config"),)

    def test_a_lazy_import_does_not_hide_a_cycle(self, tmp_path: Path) -> None:
        g = graph_of(
            tmp_path,
            {
                "a/x.py": "import qorvexa.b",
                "b/x.py": "def f():\n    import qorvexa.a\n",
            },
        )
        assert ac.find_cycles(g.adjacency()) == (("a", "b"),)
        assert g.edges[("b", "a")][0].kind == "function"

    def test_type_checking_import_counts_and_is_labelled(self, tmp_path: Path) -> None:
        g = graph_of(
            tmp_path,
            {
                "a/x.py": "import qorvexa.b",
                "b/x.py": (
                    "from typing import TYPE_CHECKING\nif TYPE_CHECKING:\n    import qorvexa.a\n"
                ),
            },
        )
        assert ac.find_cycles(g.adjacency()) == (("a", "b"),)
        assert g.edges[("b", "a")][0].kind == "type_checking"

    def test_split_package_cycle_between_subunits(self, tmp_path: Path) -> None:
        g = graph_of(
            tmp_path,
            {
                "industrial/p/x.py": "import qorvexa.industrial.q",
                "industrial/q/x.py": "from qorvexa.industrial.p import y",
            },
        )
        assert ac.find_cycles(g.adjacency()) == (("industrial.p", "industrial.q"),)

    def test_large_chain_does_not_exhaust_recursion(self) -> None:
        adjacency = {f"u{i}": [f"u{i + 1}"] for i in range(400)}
        adjacency["u400"] = []
        assert ac.find_cycles(adjacency) == ()


# ============================================================================ import resolution
class TestImportResolution:
    @pytest.mark.parametrize(
        "source",
        [
            "import qorvexa.b",
            "import qorvexa.b.sub",
            "import qorvexa.b as other",
            "from qorvexa.b import thing",
            "from qorvexa.b.sub import thing",
            "from qorvexa import b",
            "from qorvexa import b as other",
        ],
    )
    def test_absolute_forms(self, tmp_path: Path, source: str) -> None:
        g = graph_of(tmp_path, {"a/x.py": source, "b/y.py": "", "b/sub.py": ""})
        assert edges_of(g) == {("a", "b")}

    def test_relative_forms_resolve_against_the_file_package(self, tmp_path: Path) -> None:
        g = graph_of(
            tmp_path,
            {
                "a/sub/x.py": "from .. import y\nfrom ..z import w\nfrom . import q\n",
                "a/y.py": "",
                "a/z.py": "",
                "a/sub/q.py": "",
                "b/m.py": "from . import n\nfrom .n import thing\n",
                "b/n.py": "",
            },
        )
        assert edges_of(g) == set()  # all relative imports stay inside their own unit

    def test_relative_import_that_leaves_the_unit_is_an_edge(self, tmp_path: Path) -> None:
        g = graph_of(tmp_path, {"a/x.py": "from .. import b\nfrom ..b import thing", "b/y.py": ""})
        assert edges_of(g) == {("a", "b")}

    def test_root_module_is_a_unit_and_importable_by_name(self, tmp_path: Path) -> None:
        g = graph_of(
            tmp_path,
            {"config.py": "", "a/x.py": "from qorvexa.config import S\nimport qorvexa.config"},
        )
        assert edges_of(g) == {("a", "config")}

    def test_from_package_import_split_subunit(self, tmp_path: Path) -> None:
        g = graph_of(
            tmp_path,
            {"a/x.py": "from qorvexa.industrial import ontology", "industrial/ontology/m.py": ""},
        )
        assert edges_of(g) == {("a", "industrial.ontology")}

    def test_split_package_deep_import_resolves_to_the_subunit(self, tmp_path: Path) -> None:
        g = graph_of(
            tmp_path,
            {
                "a/x.py": "from qorvexa.industrial.ontology.model import M",
                "industrial/ontology/model.py": "",
            },
        )
        assert edges_of(g) == {("a", "industrial.ontology")}

    def test_every_import_in_one_statement_is_counted(self, tmp_path: Path) -> None:
        g = graph_of(
            tmp_path, {"a/x.py": "import qorvexa.b, qorvexa.c", "b/y.py": "", "c/y.py": ""}
        )
        assert edges_of(g) == {("a", "b"), ("a", "c")}

    def test_try_except_import_counts(self, tmp_path: Path) -> None:
        g = graph_of(
            tmp_path,
            {"a/x.py": "try:\n    import qorvexa.b\nexcept ImportError:\n    pass\n", "b/y.py": ""},
        )
        assert edges_of(g) == {("a", "b")}

    def test_evidence_has_file_line_target_and_kind(self, tmp_path: Path) -> None:
        g = graph_of(tmp_path, {"a/x.py": "\n\nfrom qorvexa.b import thing\n", "b/y.py": ""})
        (ev,) = g.edges[("a", "b")]
        assert (ev.file, ev.line, ev.target, ev.kind) == ("a/x.py", 3, "qorvexa.b", "module")


class TestNoFalsePositives:
    def test_strings_comments_and_docstrings_are_not_imports(self, tmp_path: Path) -> None:
        g = graph_of(
            tmp_path,
            {
                "a/x.py": (
                    '"""import qorvexa.b"""\n# import qorvexa.b\ntext = "from qorvexa.b import y"\n'
                ),
                "b/y.py": "",
            },
        )
        assert edges_of(g) == set()

    def test_attribute_use_without_an_import_is_not_an_edge(self, tmp_path: Path) -> None:
        g = graph_of(tmp_path, {"a/x.py": "value = qorvexa.b\n", "b/y.py": ""})
        assert edges_of(g) == set()

    def test_importing_the_package_root_depends_on_the_root_unit_only(self, tmp_path: Path) -> None:
        g = graph_of(tmp_path, {"a/x.py": "import qorvexa\n", "b/y.py": ""})
        assert edges_of(g) == {("a", "(package)")}

    def test_look_alike_package_names_are_not_confused(self, tmp_path: Path) -> None:
        g = graph_of(
            tmp_path,
            {
                "a/x.py": (
                    "import qorvexa_extra\nimport qorvexafoo.b\nfrom qorvexa_extra import b\n"
                ),
                "b/y.py": "",
            },
        )
        assert edges_of(g) == set()
        assert {lib for (_, lib) in g.third_party} == {"qorvexa_extra", "qorvexafoo"}

    def test_stdlib_is_not_third_party_but_other_libraries_are(self, tmp_path: Path) -> None:
        g = graph_of(
            tmp_path, {"a/x.py": "import os\nimport json\nimport requests\nfrom fastapi import X\n"}
        )
        assert {lib for (_, lib) in g.third_party} == {"requests", "fastapi"}

    def test_pattern_for_api_does_not_match_a_similarly_named_unit(self, tmp_path: Path) -> None:
        rules = """
            split_packages = []
            [[rule]]
            id = "no-api"
            kind = "forbidden_importers"
            description = "d"
            targets = ["api"]
            allowed_importers = []
            """
        report = analyse(
            tmp_path,
            {"a/x.py": "import qorvexa.api_client", "api_client/y.py": "", "api/z.py": ""},
            rules,
        )
        assert report.new == ()


# ============================================================================ rules
RULES = """
    split_packages = ["industrial"]

    [[rule]]
    id = "contracts-leaf"
    kind = "only_allowed_imports"
    description = "contracts imports only config"
    units = ["contracts"]
    allowed = ["config"]

    [[rule]]
    id = "no-api"
    kind = "forbidden_importers"
    description = "nobody imports api"
    targets = ["api"]
    allowed_importers = ["main"]

    [[rule]]
    id = "domain-solver"
    kind = "forbidden_edges"
    description = "domain avoids solver"
    sources = ["industrial.*"]
    targets = ["solver"]

    [[rule]]
    id = "domain-libs"
    kind = "forbidden_third_party"
    description = "no web or orm in domain"
    units = ["domain", "industrial.*"]
    libraries = ["fastapi", "sqlalchemy"]
    """


class TestRules:
    def test_only_allowed_imports(self, tmp_path: Path) -> None:
        report = analyse(
            tmp_path,
            {
                "contracts/x.py": "import qorvexa.config\nimport qorvexa.anomaly",
                "config.py": "",
                "anomaly/y.py": "",
            },
            RULES,
        )
        assert [(v.rule, v.source, v.target) for v in report.new] == [
            ("contracts-leaf", "contracts", "anomaly")
        ]

    def test_forbidden_importers_with_an_allowed_importer(self, tmp_path: Path) -> None:
        report = analyse(
            tmp_path,
            {"main/x.py": "import qorvexa.api", "auth/y.py": "import qorvexa.api", "api/z.py": ""},
            RULES,
        )
        assert [(v.rule, v.source) for v in report.new] == [("no-api", "auth")]

    def test_forbidden_edges_use_patterns(self, tmp_path: Path) -> None:
        report = analyse(
            tmp_path,
            {
                "industrial/a/x.py": "import qorvexa.solver",
                "industrial/b/x.py": "import qorvexa.other",
                "domain/y.py": "import qorvexa.solver",
                "solver/z.py": "",
                "other/z.py": "",
            },
            RULES,
        )
        assert [(v.rule, v.source, v.target) for v in report.new] == [
            ("domain-solver", "industrial.a", "solver")
        ]

    def test_forbidden_third_party(self, tmp_path: Path) -> None:
        report = analyse(
            tmp_path,
            {
                "domain/x.py": "import sqlalchemy\nimport numpy",
                "industrial/p/y.py": "from fastapi import Depends",
                "api/z.py": "import fastapi",  # api is not a domain unit
            },
            RULES,
        )
        assert sorted((v.source, v.target) for v in report.new) == [
            ("domain", "sqlalchemy"),
            ("industrial.p", "fastapi"),
        ]

    def test_violation_evidence_lists_every_offending_import(self, tmp_path: Path) -> None:
        report = analyse(
            tmp_path,
            {
                "contracts/x.py": "import qorvexa.anomaly",
                "contracts/y.py": "from qorvexa.anomaly import z",
                "anomaly/z.py": "",
            },
            RULES,
        )
        (v,) = report.new
        assert [(e.file, e.line) for e in v.evidence] == [
            ("contracts/x.py", 1),
            ("contracts/y.py", 1),
        ]

    @pytest.mark.parametrize(
        ("rules", "message"),
        [
            ('[[rule]]\nid = "x"\nkind = "nope"\ndescription = "d"\n', "unknown kind"),
            (
                '[[rule]]\nid = "x"\nkind = "forbidden_edges"\nsources = []\ntargets = []\n',
                "description",
            ),
            (
                (
                    '[[rule]]\nid = "cycle"\nkind = "forbidden_edges"\n'
                    'description = "d"\nsources = []\ntargets = []\n'
                ),
                "reserved",
            ),
            (
                '[[rule]]\nid = "x"\nkind = "forbidden_edges"\ndescription = "d"\nsources = []\n',
                "targets",
            ),
            ("this is not toml", "cannot read rules"),
            ("split_packages = 3", "split_packages"),
        ],
    )
    def test_invalid_rules_are_rejected(self, tmp_path: Path, rules: str, message: str) -> None:
        with pytest.raises(ac.ConfigError, match=message):
            analyse(tmp_path, {"a/x.py": ""}, rules)

    def test_duplicate_rule_ids_are_rejected(self, tmp_path: Path) -> None:
        one = 'kind = "forbidden_edges"\ndescription = "d"\nsources = []\ntargets = []\n'
        with pytest.raises(ac.ConfigError, match="duplicate rule id"):
            analyse(tmp_path, {"a/x.py": ""}, f'[[rule]]\nid = "x"\n{one}[[rule]]\nid = "x"\n{one}')


# ============================================================================ baseline
CYCLE_FILES = {"a/x.py": "import qorvexa.b", "b/y.py": "import qorvexa.a"}
CYCLE_ENTRY = """
    [[known]]
    rule = "cycle"
    from = "a+b"
    to = ""
    reason = "tracked"
    """


class TestBaseline:
    def test_without_a_baseline_every_violation_is_new(self, tmp_path: Path) -> None:
        report = analyse(tmp_path, CYCLE_FILES)
        assert [v.rule for v in report.new] == ["cycle"] and report.exit_code == ac.EXIT_VIOLATIONS

    def test_known_violation_passes_but_is_still_reported(self, tmp_path: Path) -> None:
        report = analyse(tmp_path, CYCLE_FILES, baseline=CYCLE_ENTRY)
        assert report.new == () and report.stale == () and report.exit_code == ac.EXIT_OK
        assert [(v.rule, b.reason) for v, b in report.known] == [("cycle", "tracked")]
        text = ac.render_text(report, (), graph_detail=False)
        assert "KNOWN violations (in the baseline, still present): 1" in text
        assert "baseline reason: tracked" in text

    def test_a_new_violation_fails_even_with_a_baseline(self, tmp_path: Path) -> None:
        files = {**CYCLE_FILES, "c/z.py": "import qorvexa.d", "d/w.py": "import qorvexa.c"}
        report = analyse(tmp_path, files, baseline=CYCLE_ENTRY)
        assert [v.source for v in report.new] == ["c+d"] and report.exit_code == ac.EXIT_VIOLATIONS

    def test_stale_baseline_entry_fails_so_the_baseline_only_shrinks(self, tmp_path: Path) -> None:
        report = analyse(tmp_path, {"a/x.py": "", "b/y.py": ""}, baseline=CYCLE_ENTRY)
        assert report.new == () and len(report.stale) == 1
        assert report.exit_code == ac.EXIT_VIOLATIONS

    @pytest.mark.parametrize(
        ("baseline", "message"),
        [
            ('[[known]]\nrule = "cycle"\nfrom = "a+b"\nto = ""\n', "reason"),
            ('[[known]]\nrule = "cycle"\nfrom = "a+b"\nto = ""\nreason = ""\n', "reason"),
            (
                '[[known]]\nrule = "unknown-rule"\nfrom = "a"\nto = "b"\nreason = "r"\n',
                "unknown rule",
            ),
            ("not toml at all", "cannot read baseline"),
        ],
    )
    def test_invalid_baselines_are_rejected(
        self, tmp_path: Path, baseline: str, message: str
    ) -> None:
        with pytest.raises(ac.ConfigError, match=message):
            analyse(tmp_path, CYCLE_FILES, baseline=baseline)

    def test_duplicate_baseline_entries_are_rejected(self, tmp_path: Path) -> None:
        with pytest.raises(ac.ConfigError, match="duplicate baseline entry"):
            analyse(tmp_path, CYCLE_FILES, baseline=CYCLE_ENTRY + CYCLE_ENTRY)


ORDER_FILES = {
    "api/a.py": "import qorvexa.auth\nimport qorvexa.db",
    "auth/b.py": "import qorvexa.api\nimport qorvexa.db",
    "db/c.py": "import qorvexa.auth",
    "config.py": "",
}


# ============================================================================ determinism and cli
class TestDeterminismAndCli:
    def test_output_is_identical_regardless_of_file_creation_order(self, tmp_path: Path) -> None:
        forward = make_tree(tmp_path / "one", ORDER_FILES)
        backward = make_tree(tmp_path / "two", dict(reversed(list(ORDER_FILES.items()))))
        rules = write(tmp_path, "rules.toml", NO_RULES)
        texts = []
        for root in (forward, backward):
            report, parsed = ac.analyse(root, rules, None)
            texts.append((ac.render_text(report, parsed, True), ac.render_json(report)))
        assert texts[0] == texts[1]

    def test_repeated_runs_are_identical_and_free_of_absolute_paths(self, tmp_path: Path) -> None:
        root = make_tree(tmp_path, ORDER_FILES)
        rules = write(tmp_path, "rules.toml", NO_RULES)
        first = ac.render_text(*self._run(root, rules))
        second = ac.render_text(*self._run(root, rules))
        assert first == second and str(tmp_path) not in first

    @staticmethod
    def _run(root: Path, rules: Path) -> tuple[ac.Report, tuple[ac.Rule, ...], bool]:
        report, parsed = ac.analyse(root, rules, None)
        return report, parsed, True

    def test_cli_exit_codes_and_json(
        self, tmp_path: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        root = make_tree(tmp_path, CYCLE_FILES)
        rules = write(tmp_path, "rules.toml", NO_RULES)
        base = write(tmp_path, "baseline.toml", CYCLE_ENTRY)
        common = ["--src", str(root), "--rules", str(rules)]
        assert ac.main([*common, "--baseline", str(base)]) == ac.EXIT_OK
        assert ac.main([*common, "--no-baseline"]) == ac.EXIT_VIOLATIONS
        capsys.readouterr()
        assert ac.main([*common, "--no-baseline", "--format", "json"]) == ac.EXIT_VIOLATIONS
        doc = json.loads(capsys.readouterr().out)
        assert doc["result"] == "FAIL" and doc["cycles"] == [["a", "b"]]
        assert doc["graph"] == {"a": ["b"], "b": ["a"]}

    def test_cli_configuration_errors_exit_2(
        self, tmp_path: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        rules = write(tmp_path, "rules.toml", NO_RULES)
        assert ac.main(["--src", str(tmp_path / "missing"), "--rules", str(rules)]) == ac.EXIT_ERROR
        assert "source root not found" in capsys.readouterr().err
        broken = make_tree(tmp_path, {"a/x.py": "def broken(:\n"}, name="broken")
        assert ac.main(["--src", str(broken), "--rules", str(rules)]) == ac.EXIT_ERROR
        assert "cannot parse a/x.py" in capsys.readouterr().err
        assert (
            ac.main(["--src", str(broken), "--rules", str(tmp_path / "none.toml")]) == ac.EXIT_ERROR
        )

    def test_print_baseline_emits_entries_to_review(
        self, tmp_path: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        root = make_tree(tmp_path, CYCLE_FILES)
        rules = write(tmp_path, "rules.toml", NO_RULES)
        assert (
            ac.main(["--src", str(root), "--rules", str(rules), "--print-baseline"]) == ac.EXIT_OK
        )
        out = capsys.readouterr().out
        assert 'rule = "cycle"' in out and 'from = "a+b"' in out and "TODO: justify" in out


# ============================================================================ the real source tree
@pytest.fixture(scope="module")
def real_report() -> ac.Report:
    tools = BACKEND / "tools"
    report, _ = ac.analyse(
        BACKEND / "src" / "qorvexa",
        tools / "architecture_rules.toml",
        tools / "architecture_baseline.toml",
    )
    return report


class TestRealSourceTree:
    def test_the_source_tree_matches_the_committed_baseline_exactly(
        self, real_report: ac.Report
    ) -> None:
        assert [v.key for v in real_report.new] == []
        assert [b.key for b in real_report.stale] == []
        assert real_report.exit_code == ac.EXIT_OK

    def test_every_known_violation_has_a_reason(self, real_report: ac.Report) -> None:
        assert real_report.known and all(b.reason.strip() for _, b in real_report.known)
