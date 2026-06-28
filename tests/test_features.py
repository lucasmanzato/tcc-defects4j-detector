"""Tests for the missNullCheckP pattern detector.

Uses real Defects4J diffs as fixtures. Each function under test now lives
in ``src/patterns/miss_null_check_p.py``; the detector class
``MissNullCheckPDetector`` orchestrates them through
``extract_evidence`` / ``score`` / ``find_matches``.
"""
from __future__ import annotations

from datetime import datetime
from pathlib import Path

import pytest

from src.diff_parser import parse_unified_diff
from src.patterns.miss_null_check_p import (
    MissNullCheckPDetector,
    classify_line,
    detect_null_check,
    diff_size_lines,
    fix_replaces_existing_use,
    has_null_check_added,
    is_bugfix_message,
    is_defensive_param_check,
    touches_test_files_only,
    variable_used_before,
)
from src.models import Commit, FileDiff, NullCheckKind

_DETECTOR = MissNullCheckPDetector()
extract_evidence = _DETECTOR.extract_evidence
find_matches = _DETECTOR.find_matches

FIXTURES = Path(__file__).parent / "fixtures"


def _read(name: str) -> str:
    return (FIXTURES / name).read_text(encoding="utf-8")


def _make_commit(message: str, files: tuple[FileDiff, ...]) -> Commit:
    return Commit(
        sha="deadbeef" * 5,
        message=message,
        author="dev",
        date=datetime(2020, 1, 1),
        files=files,
        url="https://example/commit",
    )


# --- detect_null_check -------------------------------------------------------
def test_detect_lang33_classifies_as_ternary():
    files = parse_unified_diff(_read("lang_33.diff"))
    assert detect_null_check(files[0].added_lines) is NullCheckKind.TERNARY


def test_detect_math4_classifies_as_guard_return():
    files = parse_unified_diff(_read("math_4.diff"))
    added = tuple(line for f in files for line in f.added_lines)
    assert detect_null_check(added) is NullCheckKind.GUARD_RETURN


def test_detect_require_non_null_wins_over_guard():
    added = ("Objects.requireNonNull(x);", "if (y == null) throw new RuntimeException();")
    assert detect_null_check(added) is NullCheckKind.REQUIRE_NON_NULL


def test_detect_guard_throw_when_throw_present():
    added = ("if (x == null) {", "throw new IllegalArgumentException();", "}")
    assert detect_null_check(added) is NullCheckKind.GUARD_THROW


def test_detect_returns_none_when_no_null_logic():
    added = ("int total = a + b;", "list.add(total);")
    assert detect_null_check(added) is NullCheckKind.NONE


# --- guard_wrap (negative-polarity null check, missNullCheckN shape) --------
def test_detect_guard_wrap_when_only_not_null_if_present():
    added = ("if (data != null) {", "value = data.process();", "}")
    assert detect_null_check(added) is NullCheckKind.GUARD_WRAP


def test_classify_line_recognises_guard_wrap():
    assert classify_line("if (this.dataset != null) {") is NullCheckKind.GUARD_WRAP
    assert classify_line("if (owner != null) {") is NullCheckKind.GUARD_WRAP


def test_guard_wrap_does_not_fire_on_loop_or_while_or_assert():
    """``!= null`` is the most common Java idiom (loop conditions, while
    guards, assertions). Restricting the regex to an ``if (`` opener must
    keep these from being misclassified as a null-check fix."""
    assert classify_line("while (cur != null) {") is NullCheckKind.NONE
    assert classify_line("for (Node n = head; n != null; n = n.next) {") is NullCheckKind.NONE
    assert classify_line("assert x != null;") is NullCheckKind.NONE


def test_guard_wrap_does_not_override_existing_equals_comparison():
    """A line with both polarities must still prefer the ``== null`` path
    (unchanged priority order)."""
    assert classify_line("if (a == null || b != null) return;") is NullCheckKind.GUARD_RETURN


def test_detect_null_check_prefers_equals_polarity_when_both_present():
    added = ("if (this.dataset == null) {", "return 0.0;", "}", "if (this.dataset != null) {", "use();", "}")
    assert detect_null_check(added) is NullCheckKind.GUARD_RETURN


def test_has_null_check_added_true_for_lang33():
    files = parse_unified_diff(_read("lang_33.diff"))
    assert has_null_check_added(files[0].added_lines) is True


# --- variable_used_before ----------------------------------------------------
def test_variable_used_before_true_when_var_in_context():
    files = parse_unified_diff(_read("lang_33.diff"))
    # "array" is in the context above the changed line in Lang 33.
    assert variable_used_before(files[0]) is True


def test_variable_used_before_false_when_var_brand_new():
    fd = FileDiff(
        path="Foo.java",
        patch="",
        added_lines=("if (brandNew == null) return;",),
        removed_lines=(),
        context_lines=("public void foo() {", "int other = 1;"),
    )
    assert variable_used_before(fd) is False


# --- fix_replaces_existing_use ----------------------------------------------
def test_fix_replaces_existing_use_true_when_var_in_removed():
    fd = FileDiff(
        path="Foo.java",
        patch="",
        added_lines=("classes[i] = array[i] == null ? null : array[i].getClass();",),
        removed_lines=("classes[i] = array[i].getClass();",),
        context_lines=(),
    )
    assert fix_replaces_existing_use(fd) is True


def test_fix_replaces_existing_use_false_when_no_removed_uses():
    fd = FileDiff(
        path="Foo.java",
        patch="",
        added_lines=("if (input == null) return Result.empty();",),
        removed_lines=(),
        context_lines=(),
    )
    assert fix_replaces_existing_use(fd) is False


def test_fix_replaces_existing_use_false_when_unrelated_removal():
    fd = FileDiff(
        path="Foo.java",
        patch="",
        added_lines=("if (input == null) return;",),
        removed_lines=("logger.info('hi');",),
        context_lines=(),
    )
    assert fix_replaces_existing_use(fd) is False


def test_fix_replaces_use_lang33_fixture():
    files = parse_unified_diff(_read("lang_33.diff"))
    assert fix_replaces_existing_use(files[0]) is True


def test_fix_replaces_existing_use_true_for_guard_wrap_variable():
    """The fix-replaces-use signal must also recognise the variable protected
    by a ``!= null`` wrap (guard_wrap), not just ``== null`` forms."""
    fd = FileDiff(
        path="Foo.java",
        patch="",
        added_lines=("if (data != null) {", "value = data.process();", "}"),
        removed_lines=("value = data.process();",),
        context_lines=(),
    )
    assert fix_replaces_existing_use(fd) is True


def test_variable_used_before_true_for_guard_wrap_variable_in_context():
    fd = FileDiff(
        path="Foo.java",
        patch="",
        added_lines=("if (data != null) {", "value = data.process();", "}"),
        removed_lines=(),
        context_lines=("Data data = repository.find(key);",),
    )
    assert variable_used_before(fd) is True


# --- is_defensive_param_check (v0.3.2 — replaces old adds_new_method_declaration)
def test_is_defensive_param_check_true_when_null_check_on_method_param():
    """Canonical defensive coding: pure addition of a method whose parameter
    is null-checked at the boundary. Penalty must fire."""
    fd = FileDiff(
        path="Foo.java",
        patch="",
        added_lines=(
            "public Result process(Input input) {",
            "if (input == null) return Result.empty();",
            "return Result.ok(input.value());",
            "}",
        ),
        removed_lines=(),
        context_lines=(),
    )
    assert is_defensive_param_check(fd) is True


def test_is_defensive_param_check_false_when_null_check_on_local_variable():
    """Real fix shape: pure addition, but the null check protects a LOCAL
    variable (not a parameter). Penalty must NOT fire — this is internal
    fix territory."""
    fd = FileDiff(
        path="Foo.java",
        patch="",
        added_lines=(
            "public Result lookup(String key) {",
            "Object data = cache.get(key);",
            "if (data == null) return fallback.compute(key);",
            "return data.process();",
            "}",
        ),
        removed_lines=(),
        context_lines=(),
    )
    assert is_defensive_param_check(fd) is False


def test_is_defensive_param_check_false_when_file_also_removes_lines():
    """Any removed line in the file means it is not a pure addition. The
    commit is modifying existing logic — treat as fix, no penalty."""
    fd = FileDiff(
        path="Foo.java",
        patch="",
        added_lines=(
            "private void newHelper(Node n) {",
            "if (n == null) return;",
            "n.process();",
            "}",
        ),
        removed_lines=("oldInlineCall(n);",),
        context_lines=(),
    )
    assert is_defensive_param_check(fd) is False


def test_is_defensive_param_check_false_when_no_method_declared():
    """Pure addition of a few lines inside an existing method body (with no
    new method declaration) is not a defensive-param case."""
    fd = FileDiff(
        path="Foo.java",
        patch="",
        added_lines=("if (x == null) return null;",),
        removed_lines=(),
        context_lines=("public void existingMethod(int x) {",),
    )
    assert is_defensive_param_check(fd) is False


def test_is_defensive_param_check_handles_constructor():
    """Constructors are methods too — input validation in a new constructor
    is defensive programming and must trigger the penalty."""
    fd = FileDiff(
        path="Foo.java",
        patch="",
        added_lines=(
            "public Foo(Bar bar) {",
            "if (bar == null) throw new IllegalArgumentException();",
            "this.bar = bar;",
            "}",
        ),
        removed_lines=(),
        context_lines=(),
    )
    assert is_defensive_param_check(fd) is True


def test_is_defensive_param_check_handles_generics_in_param_list():
    """Generic types must not confuse the parameter-name extractor:
    ``Map<String, Object> data`` is one parameter named ``data``."""
    fd = FileDiff(
        path="Foo.java",
        patch="",
        added_lines=(
            "public void process(Map<String, Object> data) {",
            "if (data == null) return;",
            "}",
        ),
        removed_lines=(),
        context_lines=(),
    )
    assert is_defensive_param_check(fd) is True


# --- v0.5.0: security keywords -----------------------------------------------
def test_security_keyword_activates_is_likely_bugfix():
    """Commit messages with '[SECURITY' or 'security' must set is_likely_bugfix."""
    assert is_bugfix_message("[SECURITY-1234]") is True
    assert is_bugfix_message("Fix security vulnerability in parser") is True
    assert is_bugfix_message("security patch for session handling") is True


def test_security_keyword_cve_activates_is_likely_bugfix():
    assert is_bugfix_message("CVE-2025-1234 patch") is True
    assert is_bugfix_message("Mitigate cve-2024-9999") is True


def test_security_keyword_does_not_fire_on_unrelated_message():
    assert is_bugfix_message("Add logging for performance") is False
    assert is_bugfix_message("Migrate code base to Java 21") is False


# --- v0.5.0: Optional/nonNull forms ------------------------------------------
def test_optional_ofnullable_classified_as_optional_wrap():
    """``Optional.ofNullable(x)`` is a null-safe wrapper — must be detected."""
    assert classify_line("return Optional.ofNullable(value);") is NullCheckKind.OPTIONAL_WRAP


def test_objects_nonnull_classified_as_optional_wrap():
    """``Objects.nonNull(x)`` used as a predicate is a null guard."""
    assert classify_line("if (Objects.nonNull(result)) {") is NullCheckKind.OPTIONAL_WRAP


def test_objects_nonnull_method_ref_classified_as_optional_wrap():
    """Stream filter with ``Objects::nonNull`` is a null guard in the detect aggregate."""
    added = (".filter(Objects::nonNull)",)
    assert has_null_check_added(added) is True
    assert detect_null_check(added) is NullCheckKind.OPTIONAL_WRAP


def test_optional_wrap_does_not_overshadow_require_non_null():
    """requireNonNull always wins over Optional forms — priority order preserved."""
    added = (
        "Objects.requireNonNull(x);",
        "return Optional.ofNullable(y);",
    )
    assert detect_null_check(added) is NullCheckKind.REQUIRE_NON_NULL


# --- v0.5.0: refactor/migration penalty (missNullCheckP) --------------------
def test_refactor_message_sets_is_refactor_in_evidence():
    """Commit messages that describe migrations must set is_refactor_or_migration."""
    fd = FileDiff(
        path="Foo.java",
        patch="",
        added_lines=("if (x != null) { use(x); }",),
        removed_lines=("use(x);",),
        context_lines=(),
    )
    commit = _make_commit("Migrate code base to Java 21", (fd,))
    ev = extract_evidence(commit)
    assert ev.is_refactor_or_migration is True


def test_dependency_update_sets_is_refactor_in_evidence():
    fd = FileDiff(
        path="Foo.java",
        patch="",
        added_lines=("if (x == null) return;",),
        removed_lines=(),
        context_lines=("Object x = get();",),
    )
    commit = _make_commit("Update dependency org.example to v2.0", (fd,))
    ev = extract_evidence(commit)
    assert ev.is_refactor_or_migration is True


def test_refactor_penalty_reduces_score():
    """is_refactor_or_migration must subtract enough to matter on a baseline candidate."""
    fd = FileDiff(
        path="Foo.java",
        patch="",
        added_lines=("if (x != null) { use(x); }",),
        removed_lines=("use(x);",),
        context_lines=("Object x = get();",),
    )
    commit_fix = _make_commit("Fix NPE in process", (fd,))
    commit_refactor = _make_commit("Migrate code base to Java 21", (fd,))
    score_fix = _DETECTOR.score(extract_evidence(commit_fix))
    score_refactor = _DETECTOR.score(extract_evidence(commit_refactor))
    assert score_refactor < score_fix


def test_non_refactor_message_does_not_set_signal():
    fd = FileDiff(
        path="Foo.java",
        patch="",
        added_lines=("if (x == null) return null;",),
        removed_lines=("return x.value();",),
        context_lines=(),
    )
    commit = _make_commit("Fix NullPointerException in parser", (fd,))
    ev = extract_evidence(commit)
    assert ev.is_refactor_or_migration is False


def test_is_defensive_param_check_handles_annotations_and_final():
    fd = FileDiff(
        path="Foo.java",
        patch="",
        added_lines=(
            "public void run(@NotNull final String name) {",
            "if (name == null) return;",
            "}",
        ),
        removed_lines=(),
        context_lines=(),
    )
    assert is_defensive_param_check(fd) is True


def test_is_defensive_param_check_true_for_guard_wrap_on_new_method_param():
    """Defensive coding via the negative-polarity wrap must trigger the
    penalty exactly like the ``== null`` forms do."""
    fd = FileDiff(
        path="Foo.java",
        patch="",
        added_lines=(
            "public void run(Foo foo) {",
            "if (foo != null) {",
            "foo.process();",
            "}",
            "}",
        ),
        removed_lines=(),
        context_lines=(),
    )
    assert is_defensive_param_check(fd) is True


# --- is_defensive_param_check + GitHub file ``status`` (new signal) --------
def test_is_defensive_param_check_true_when_status_added_despite_removed_lines():
    """``status == "added"`` is GitHub's authoritative signal that the file
    did not exist before. It must let the defensive check run even if
    ``removed_lines`` is (abnormally) non-empty, which the old
    removed-lines-only guard would have blocked."""
    fd = FileDiff(
        path="Foo.java",
        patch="",
        added_lines=(
            "public Result process(Input input) {",
            "if (input == null) return Result.empty();",
            "return Result.ok(input.value());",
            "}",
        ),
        removed_lines=("\\ No newline at end of file",),
        context_lines=(),
        status="added",
    )
    assert is_defensive_param_check(fd) is True


def test_is_defensive_param_check_false_when_removed_lines_and_status_modified():
    """Default/explicit ``status == "modified"`` preserves the original
    behaviour: any removed lines disable the defensive-check penalty."""
    fd = FileDiff(
        path="Foo.java",
        patch="",
        added_lines=(
            "private void newHelper(Node n) {",
            "if (n == null) return;",
            "n.process();",
            "}",
        ),
        removed_lines=("oldInlineCall(n);",),
        context_lines=(),
        status="modified",
    )
    assert is_defensive_param_check(fd) is False


def test_is_defensive_param_check_false_on_lang33_fixture():
    """Lang 33 is a surgical fix to existing logic — no method is declared.
    Must remain unflagged regardless of the heuristic refinement."""
    files = parse_unified_diff(_read("lang_33.diff"))
    assert is_defensive_param_check(files[0]) is False


# --- is_bugfix_message -------------------------------------------------------
@pytest.mark.parametrize(
    "msg,expected",
    [
        ("Fix NPE in toClass when array element is null", True),
        ("Avoid NullPointerException when value missing", True),
        ("handle null input properly", True),
        ("Add new feature for chart rendering", False),
        ("Refactor utility class", False),
        ("", False),
    ],
)
def test_is_bugfix_message(msg: str, expected: bool):
    assert is_bugfix_message(msg) is expected


# --- size / test-only --------------------------------------------------------
def test_diff_size_lines_counts_added_and_removed():
    files = parse_unified_diff(_read("lang_33.diff"))
    size = diff_size_lines(files)
    assert size >= 2  # 1 added + 1 removed minimum


def test_touches_test_files_only_true_for_test_path():
    fd = FileDiff(path="src/test/FooTest.java", patch="", added_lines=(), removed_lines=(), context_lines=())
    assert touches_test_files_only((fd,)) is True


def test_touches_test_files_only_false_when_mixed():
    a = FileDiff(path="src/test/FooTest.java", patch="", added_lines=(), removed_lines=(), context_lines=())
    b = FileDiff(path="src/main/Foo.java", patch="", added_lines=(), removed_lines=(), context_lines=())
    assert touches_test_files_only((a, b)) is False


def test_touches_test_files_only_false_when_no_files():
    assert touches_test_files_only(()) is False


# --- extract_evidence integration -------------------------------------------
def test_extract_evidence_for_lang33_like_commit():
    files = parse_unified_diff(_read("lang_33.diff"))
    commit = _make_commit("LANG-747 fix NPE in ClassUtils.toClass for null elements", files)
    ev = extract_evidence(commit)
    assert ev.has_null_check_added is True
    assert ev.null_check_construct is NullCheckKind.TERNARY
    assert ev.fix_replaces_existing_use is True
    assert ev.var_was_used_before is True
    assert ev.is_defensive_param_check is False
    assert ev.is_likely_bugfix is True
    assert ev.touches_test_files_only is False
    assert ev.diff_size_lines >= 2


def test_classify_line_recognises_each_construct():
    assert classify_line("if (x == null) return null;") is NullCheckKind.GUARD_RETURN
    assert classify_line(
        "if (x == null) {", neighbours=("throw new RuntimeException();",)
    ) is NullCheckKind.GUARD_THROW
    assert classify_line("if (x == null) {") is NullCheckKind.GUARD_BLOCK
    assert classify_line("y = x == null ? null : x.f();") is NullCheckKind.TERNARY
    assert classify_line("Objects.requireNonNull(x);") is NullCheckKind.REQUIRE_NON_NULL
    assert classify_line("int total = a + b;") is NullCheckKind.NONE


def test_find_matches_for_lang33_returns_one_ternary_with_lineno():
    files = parse_unified_diff(_read("lang_33.diff"))
    commit = _make_commit("LANG-587 fix NPE", files)
    matches = find_matches(commit)
    assert len(matches) == 1
    m = matches[0]
    assert m.file_path.endswith("ClassUtils.java")
    assert m.construct is NullCheckKind.TERNARY
    assert m.line_number > 0
    assert "== null" in m.snippet


def test_find_matches_for_math4_returns_two_guard_returns():
    files = parse_unified_diff(_read("math_4.diff"))
    commit = _make_commit("MATH-1110 fix NPE", files)
    matches = find_matches(commit)
    assert len(matches) == 2
    assert {m.construct for m in matches} == {NullCheckKind.GUARD_RETURN}
    assert {m.file_path for m in matches} == {
        "src/main/java/org/apache/commons/math3/geometry/euclidean/threed/SubLine.java",
        "src/main/java/org/apache/commons/math3/geometry/euclidean/twod/SubLine.java",
    }


def test_find_matches_skips_test_files():
    java_main = FileDiff(
        path="src/main/java/Foo.java",
        patch="",
        added_lines=("if (x == null) return;",),
        removed_lines=(),
        context_lines=(),
        added_with_lineno=((10, "if (x == null) return;"),),
    )
    java_test = FileDiff(
        path="src/test/java/FooTest.java",
        patch="",
        added_lines=("if (x == null) return;",),
        removed_lines=(),
        context_lines=(),
        added_with_lineno=((20, "if (x == null) return;"),),
    )
    commit = _make_commit("fix npe", (java_main, java_test))
    matches = find_matches(commit)
    assert len(matches) == 1
    assert matches[0].file_path == "src/main/java/Foo.java"
    assert matches[0].line_number == 10


def test_find_matches_for_chart15_returns_both_polarities():
    """Real Defects4J fixture (Chart-15) carries an ``== null`` guard_return
    in one hunk and a ``!= null`` wrap in another. Before guard_wrap was
    added, the second location was silently dropped by find_matches."""
    files = parse_unified_diff(_read("chart_15.diff"))
    commit = _make_commit("Fix NPE in PiePlot when dataset is null", files)
    matches = find_matches(commit)
    constructs = {m.construct for m in matches}
    assert NullCheckKind.GUARD_RETURN in constructs
    assert NullCheckKind.GUARD_WRAP in constructs
    assert len(matches) == 2


def test_extract_evidence_for_unrelated_commit():
    fd = FileDiff(
        path="src/main/Foo.java",
        patch="",
        added_lines=("int total = a + b;",),
        removed_lines=(),
        context_lines=("public void foo() {",),
    )
    commit = _make_commit("Add new feature", (fd,))
    ev = extract_evidence(commit)
    assert ev.has_null_check_added is False
    assert ev.null_check_construct is NullCheckKind.NONE
    assert ev.is_likely_bugfix is False
