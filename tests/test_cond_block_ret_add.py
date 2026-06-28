"""Tests for the condBlockRetAdd pattern detector.

Covers all four canonical forms recognised by the detector, the
balanced-paren scanner used for nested method calls and multi-line
conditions, and the eliminatory rules in the scorer.
"""
from __future__ import annotations

from datetime import datetime

import pytest

from src.models import Commit, FileDiff
from src.patterns.cond_block_ret_add import (
    CondBlockRetAddDetector,
    CondReturnEvidence,
    CondReturnKind,
    classify_line,
    condition_var_used_before,
    detect_cond_return_in_file,
    fix_replaces_existing_use,
)

_DETECTOR = CondBlockRetAddDetector()


def _commit(message: str, files: tuple[FileDiff, ...]) -> Commit:
    return Commit(
        sha="deadbeef" * 5,
        message=message,
        author="dev",
        date=datetime(2020, 1, 1),
        files=files,
        url="https://example/commit",
    )


def _java(
    added: tuple[str, ...] = (),
    removed: tuple[str, ...] = (),
    context: tuple[str, ...] = (),
    path: str = "src/main/java/Foo.java",
    status: str = "modified",
) -> FileDiff:
    """Build a FileDiff with line numbers attached (simulated)."""
    with_lineno = tuple((10 + i, line) for i, line in enumerate(added))
    return FileDiff(
        path=path,
        patch="",
        added_lines=added,
        removed_lines=removed,
        context_lines=context,
        added_with_lineno=with_lineno,
        status=status,
    )


# --- classify_line: the four canonical forms --------------------------------
def test_classify_compact_one_line():
    assert classify_line("if (x == null) return null;") is CondReturnKind.COMPACT_ONE_LINE


def test_classify_compact_with_negation_and_function_call():
    assert classify_line("if (!list.isEmpty()) return list.size();") is CondReturnKind.COMPACT_ONE_LINE


def test_classify_bare_return_block():
    assert classify_line(
        "if (!removeGlobals) {",
        neighbours=("return;", "}"),
    ) is CondReturnKind.BARE_RETURN


def test_classify_return_value_block():
    assert classify_line(
        "if (n.isDelProp()) {",
        neighbours=("return true;", "}"),
    ) is CondReturnKind.RETURN_VALUE


def test_classify_return_expression_block():
    assert classify_line(
        "if (size > MAX) {",
        neighbours=("return defaultValue();", "}"),
    ) is CondReturnKind.RETURN_EXPRESSION


def test_classify_returns_none_when_no_if():
    assert classify_line("foo.bar();") is CondReturnKind.NONE
    assert classify_line("return null;") is CondReturnKind.NONE
    assert classify_line("") is CondReturnKind.NONE


def test_classify_returns_none_for_if_without_return():
    assert classify_line(
        "if (x == null) {",
        neighbours=("doSomething();", "}"),
    ) is CondReturnKind.NONE


# --- nested parens (real-world case that broke initial regex) --------------
def test_classify_handles_deeply_nested_method_calls():
    line = "if (Modifier.isAbstract(invocation.getMethod().getModifiers())) {"
    assert classify_line(line, neighbours=("return new GloballyConfiguredAnswer().answer(invocation);",)) is CondReturnKind.RETURN_EXPRESSION


def test_classify_handles_multi_line_condition():
    """The condition spans two added lines — Closure 3 in the ground truth."""
    line = "if (var != null"
    neighbours = ("&& var.getParentNode().isCatch()) {", "return true;", "}")
    assert classify_line(line, neighbours=neighbours) is CondReturnKind.RETURN_VALUE


# --- detect_cond_return_in_file ---------------------------------------------
def test_detect_in_file_picks_up_any_form():
    fd = _java(
        added=(
            "// no match here",
            "if (size > MAX) return null;",
        ),
    )
    assert detect_cond_return_in_file(fd) is CondReturnKind.COMPACT_ONE_LINE


def test_detect_in_file_returns_none_when_absent():
    fd = _java(added=("int total = a + b;", "list.add(total);"))
    assert detect_cond_return_in_file(fd) is CondReturnKind.NONE


# --- fix_replaces_existing_use ----------------------------------------------
def test_fix_replaces_use_true_when_var_in_removed():
    fd = _java(
        added=("if (list.isEmpty()) return;",),
        removed=("list.size();",),
    )
    assert fix_replaces_existing_use(fd) is True


def test_fix_replaces_use_false_when_no_removed():
    fd = _java(added=("if (input == null) return;",), removed=())
    assert fix_replaces_existing_use(fd) is False


# --- condition_var_used_before ----------------------------------------------
def test_condition_var_used_before_true_when_in_context():
    fd = _java(
        added=("if (cache.isEmpty()) return null;",),
        context=("Map<String, Object> cache = new HashMap<>();",),
    )
    assert condition_var_used_before(fd) is True


def test_condition_var_used_before_false_for_brand_new_var():
    fd = _java(
        added=("Foo brandNew = build();", "if (brandNew == null) return;"),
        context=("public void start() {",),
    )
    assert condition_var_used_before(fd) is False


# --- extract_evidence + score: integration ---------------------------------
def _evidence(form: CondReturnKind = CondReturnKind.RETURN_VALUE, **fields) -> CondReturnEvidence:
    defaults = dict(
        has_guard_added=True,
        cond_return_form=form,
        fix_replaces_existing_use=False,
        var_was_used_before=True,   # default: context signal present → no pure-new-state penalty
        is_likely_bugfix=False,
        diff_size_lines=4,
        touches_test_files_only=False,
        is_instanceof_guard=False,
        is_authorization_guard=False,
        match_count=1,
        is_new_file_guard=False,
        is_pure_new_state=False,
        is_enum_comparison=False,
        is_refactor_or_migration=False,
    )
    defaults.update(fields)
    return CondReturnEvidence(**defaults)


def test_score_zero_when_no_guard_added():
    ev = _evidence(has_guard_added=False, cond_return_form=CondReturnKind.NONE)
    assert _DETECTOR.score(ev) == 0.0


def test_score_zero_when_form_is_none():
    ev = _evidence(cond_return_form=CondReturnKind.NONE)
    assert _DETECTOR.score(ev) == 0.0


def test_score_passes_threshold_when_context_signal_present():
    """Structural signals + at least one context signal must pass the threshold.
    ``var_was_used_before=True`` (the default in ``_evidence``) supplies it."""
    ev = _evidence()
    assert _DETECTOR.score(ev) >= 0.7


def test_score_drops_below_threshold_without_any_context_signal():
    """Pure structural match with no context evidence drops below 0.7 by
    design: the guard protects newly-introduced state, not a pre-existing
    missing boundary check (Pan, Kim & Whitehead 2009)."""
    ev = _evidence(var_was_used_before=False, is_pure_new_state=True)
    assert _DETECTOR.score(ev) < 0.7


def test_score_full_evidence_reaches_one():
    ev = _evidence(
        fix_replaces_existing_use=True,
        var_was_used_before=True,
        is_likely_bugfix=True,
    )
    assert _DETECTOR.score(ev) == pytest.approx(1.0)


# --- v0.3.1 false-positive filters ------------------------------------------
def test_instanceof_guard_drops_below_threshold():
    """Java 21 ``if (!(x instanceof Type t)) return;`` is a language idiom,
    not a bug fix — penalty must take a baseline candidate below 0.7."""
    ev = _evidence(is_instanceof_guard=True)
    assert _DETECTOR.score(ev) < 0.7


def test_authorization_guard_drops_below_threshold():
    """``if (!hasPermission(...)) return`` is intentional access control."""
    ev = _evidence(is_authorization_guard=True)
    assert _DETECTOR.score(ev) < 0.7


def test_large_refactor_drops_below_threshold():
    """Many matches + large diff = refactor noise (e.g. Java 21 migration)."""
    ev = _evidence(match_count=20, diff_size_lines=2000)
    assert _DETECTOR.score(ev) < 0.7


def test_large_refactor_threshold_requires_both_conditions():
    """Just many matches (small diff) or just large diff (few matches) is
    not enough — only the combination triggers the penalty."""
    many_matches_only = _evidence(match_count=20, diff_size_lines=50)
    large_diff_only = _evidence(match_count=1, diff_size_lines=500)
    base = _evidence()
    assert _DETECTOR.score(many_matches_only) == _DETECTOR.score(base)
    assert _DETECTOR.score(large_diff_only) == _DETECTOR.score(base)


def test_fp_penalties_do_not_affect_clean_candidates():
    """A fix with no instanceof / no auth / small diff / context present stays at its score."""
    base = _evidence()
    full = _evidence(
        fix_replaces_existing_use=True,
        var_was_used_before=True,
        is_likely_bugfix=True,
    )
    assert _DETECTOR.score(base) >= 0.7
    assert _DETECTOR.score(full) == pytest.approx(1.0)


# --- v0.4.0: new-file guard penalty -----------------------------------------
def test_new_file_guard_drops_below_threshold():
    """Guard in a brand-new file (status 'added') penalised: code is new,
    no pre-existing bug exists to fix (Sobreira et al. 2018)."""
    ev = _evidence(is_new_file_guard=True)
    assert _DETECTOR.score(ev) < 0.7


def test_extract_evidence_detects_new_file_guard():
    """``FileDiff.status == 'added'`` must set ``is_new_file_guard``."""
    fd = _java(
        added=("if (x == null) return null;",),
        status="added",
    )
    commit = _commit("Add new validator", (fd,))
    ev = _DETECTOR.extract_evidence(commit)
    assert ev.is_new_file_guard is True
    assert _DETECTOR.score(ev) < 0.7


def test_new_file_guard_false_for_modified_file():
    """A new method in an existing file (status 'modified') is a legitimate
    fix shape — penalty must NOT fire (Lang 23, Lang 64 in ground truth)."""
    fd = _java(
        added=(
            "public boolean equals(Object o) {",
            "if (!(o instanceof MyClass)) return false;",
            "return value == ((MyClass) o).value;",
            "}",
        ),
        status="modified",
    )
    commit = _commit("Implement equals", (fd,))
    ev = _DETECTOR.extract_evidence(commit)
    assert ev.is_new_file_guard is False


# --- v0.4.0: pure-new-state penalty -----------------------------------------
def test_pure_new_state_drops_below_threshold():
    """No context signal and no replaced use → guard protects new state,
    not a pre-existing missing boundary check."""
    ev = _evidence(var_was_used_before=False, is_pure_new_state=True)
    assert _DETECTOR.score(ev) < 0.7


def test_extract_evidence_sets_pure_new_state_when_no_context():
    """Pure insertion with condition variable absent from context/removed."""
    fd = _java(
        added=("if (brandNew == null) return;",),
        context=("public void start() {",),
    )
    commit = _commit("add guard", (fd,))
    ev = _DETECTOR.extract_evidence(commit)
    assert ev.is_pure_new_state is True
    assert _DETECTOR.score(ev) < 0.7


def test_pure_new_state_false_when_var_in_context():
    """Variable in context window → NOT pure new state, no penalty."""
    fd = _java(
        added=("if (result == null) return;",),
        context=("Result result = compute();",),
    )
    commit = _commit("fix missing check", (fd,))
    ev = _DETECTOR.extract_evidence(commit)
    assert ev.is_pure_new_state is False
    assert _DETECTOR.score(ev) >= 0.7


def test_pure_new_state_false_when_var_in_removed():
    """Variable in removed lines → fix replaces existing use, not pure new state."""
    fd = _java(
        added=("if (result == null) return;",),
        removed=("result.process();",),
    )
    commit = _commit("fix NPE", (fd,))
    ev = _DETECTOR.extract_evidence(commit)
    assert ev.is_pure_new_state is False
    assert _DETECTOR.score(ev) >= 0.7


def test_pure_new_state_not_set_when_new_file_guard():
    """New-file commits must not double-penalise via pure-new-state as well."""
    fd = _java(
        added=("if (x == null) return null;",),
        status="added",
    )
    commit = _commit("New file", (fd,))
    ev = _DETECTOR.extract_evidence(commit)
    assert ev.is_new_file_guard is True
    assert ev.is_pure_new_state is False


# --- v0.4.0: expanded _AUTHORIZATION_RE ------------------------------------
def test_extract_evidence_detects_role_check_in_condition():
    """``hasRole`` is a role-based access control guard, not a bug fix."""
    fd = _java(
        added=("if (!user.hasRole(Role.ADMINISTRATOR)) return null;",),
    )
    commit = _commit("restrict access", (fd,))
    ev = _DETECTOR.extract_evidence(commit)
    assert ev.is_authorization_guard is True
    assert _DETECTOR.score(ev) < 0.7


# --- v0.5.0: feature-flag boolean field detection ---------------------------
def test_feature_flag_field_detected_as_authorization_guard():
    """A boolean field like ``newBuildPageEnabled`` (camelCase ending in
    ``Enabled``) is a feature-flag read, not a missing boundary check."""
    fd = _java(
        added=("if (!newBuildPageEnabled) {", "return null;", "}"),
        context=("boolean newBuildPageEnabled = isNewBuildPageEnabled();",),
    )
    commit = _commit("Fix delete button being missing", (fd,))
    ev = _DETECTOR.extract_evidence(commit)
    assert ev.is_authorization_guard is True


def test_feature_flag_field_drops_below_threshold():
    ev = _evidence(is_authorization_guard=True, var_was_used_before=True)
    assert _DETECTOR.score(ev) < 0.7


def test_feature_flag_ending_disabled_also_detected():
    fd = _java(
        added=("if (!legacyModeDisabled) return null;",),
    )
    commit = _commit("toggle legacy mode off", (fd,))
    ev = _DETECTOR.extract_evidence(commit)
    assert ev.is_authorization_guard is True


# --- v0.5.0: enum comparison penalty ----------------------------------------
def test_enum_comparison_sets_is_enum_comparison():
    """``if (d == Direction.EXACT)`` compares against an enum constant."""
    fd = _java(
        added=("if (d == Direction.EXACT) {", "return entry;", "}"),
        context=("Direction d = getDirection();",),
    )
    commit = _commit("Make getLoadedBuilds not copy all coreMap builds", (fd,))
    ev = _DETECTOR.extract_evidence(commit)
    assert ev.is_enum_comparison is True


def test_enum_comparison_drops_score():
    ev = _evidence(is_enum_comparison=True, var_was_used_before=True)
    base = _evidence(var_was_used_before=True)
    assert _DETECTOR.score(ev) < _DETECTOR.score(base)


def test_screaming_snake_constant_sets_is_enum_comparison():
    fd = _java(
        added=("if (mode == MAX_RETRIES) return;",),
        context=("int mode = getMode();",),
    )
    commit = _commit("limit retry count", (fd,))
    ev = _DETECTOR.extract_evidence(commit)
    assert ev.is_enum_comparison is True


def test_null_comparison_does_not_set_is_enum_comparison():
    """A plain null check must NOT be treated as an enum comparison."""
    fd = _java(
        added=("if (result == null) return;",),
        context=("Object result = compute();",),
    )
    commit = _commit("fix NPE", (fd,))
    ev = _DETECTOR.extract_evidence(commit)
    assert ev.is_enum_comparison is False


# --- v0.5.0: refactor/migration penalty (condBlockRetAdd) -------------------
def test_refactor_message_sets_is_refactor():
    fd = _java(
        added=("if (mode != null) {",),
        context=("Mode mode = getMode();",),
    )
    commit = _commit("Migrate code base to Java 21", (fd,))
    ev = _DETECTOR.extract_evidence(commit)
    assert ev.is_refactor_or_migration is True


def test_dependency_update_sets_is_refactor():
    fd = _java(
        added=("if (x == null) return null;",),
        context=("Object x = get();",),
    )
    commit = _commit("Update dependency org.jenkins-ci:jenkins to v2.0", (fd,))
    ev = _DETECTOR.extract_evidence(commit)
    assert ev.is_refactor_or_migration is True


def test_refactor_penalty_reduces_score_below_fix():
    """Migration commit must score lower than an identical fix commit."""
    fd = _java(
        added=("if (x == null) return null;",),
        removed=("return x.value();",),
        context=("Object x = get();",),
    )
    commit_fix = _commit("Fix NullPointerException in parser", (fd,))
    commit_refactor = _commit("Migrate code base to Java 21", (fd,))
    score_fix = _DETECTOR.score(_DETECTOR.extract_evidence(commit_fix))
    score_refactor = _DETECTOR.score(_DETECTOR.extract_evidence(commit_refactor))
    assert score_refactor < score_fix


def test_non_refactor_message_does_not_set_signal():
    fd = _java(
        added=("if (x == null) return;",),
        removed=("x.process();",),
    )
    commit = _commit("Fix NPE in data processor", (fd,))
    ev = _DETECTOR.extract_evidence(commit)
    assert ev.is_refactor_or_migration is False


# --- v0.5.0: lower large-refactor threshold (200 → 150) --------------------
def test_lower_threshold_fires_on_many_matches_medium_diff():
    """8 matches + 160 lines must now trigger the large-refactor penalty.
    Previously the threshold was 200 lines so this case was missed."""
    ev = _evidence(match_count=8, diff_size_lines=160)
    assert _DETECTOR.score(ev) < _DETECTOR.score(_evidence())


def test_lower_threshold_does_not_fire_when_diff_under_limit():
    """8 matches but only 100 lines — diff is small enough to be a real fix."""
    base = _evidence()
    ev = _evidence(match_count=8, diff_size_lines=100)
    assert _DETECTOR.score(ev) == _DETECTOR.score(base)


def test_extract_evidence_detects_can_read_in_condition():
    """``canRead`` is a resource-permission guard, not a bug fix."""
    fd = _java(
        added=("if (!acl.canRead(resource)) return;",),
    )
    commit = _commit("ACL check", (fd,))
    ev = _DETECTOR.extract_evidence(commit)
    assert ev.is_authorization_guard is True
    assert _DETECTOR.score(ev) < 0.7


# --- extract_evidence detects FP categories from condition text -------------
def test_extract_evidence_detects_java21_pattern_matching():
    """Java 21 ``instanceof Type variable`` triggers the penalty."""
    fd = _java(
        added=("if (!(o instanceof UpstreamCause uc)) return false;",),
    )
    commit = _commit("Migrate to Java 21", (fd,))
    ev = _DETECTOR.extract_evidence(commit)
    assert ev.is_instanceof_guard is True


def test_extract_evidence_does_not_flag_classic_instanceof():
    """Classic ``o instanceof Type`` (no bound variable) is the canonical
    equals() implementation form — must NOT be penalised."""
    fd = _java(
        added=(
            "public boolean equals(Object o) {",
            "if (o instanceof DelegatingMethod) {",
            "return method.equals(((DelegatingMethod) o).method);",
            "}",
        ),
    )
    commit = _commit("Implement equals", (fd,))
    ev = _DETECTOR.extract_evidence(commit)
    assert ev.is_instanceof_guard is False


def test_extract_evidence_detects_authorization_in_condition():
    fd = _java(
        added=("if (!target.hasPermission(Job.DELETE)) { return null; }",),
    )
    commit = _commit("UI menu", (fd,))
    ev = _DETECTOR.extract_evidence(commit)
    assert ev.is_authorization_guard is True


def test_extract_evidence_detects_feature_flag_in_condition():
    fd = _java(
        added=("if (!flag.getFlagValue()) return null;",),
    )
    commit = _commit("Experimental UI", (fd,))
    ev = _DETECTOR.extract_evidence(commit)
    assert ev.is_authorization_guard is True


def test_extract_evidence_counts_matches():
    fd = _java(
        added=(
            "if (x == null) return;",
            "if (y > 0) return null;",
            "if (z.isEmpty()) return defaults;",
        ),
    )
    commit = _commit("fix", (fd,))
    ev = _DETECTOR.extract_evidence(commit)
    assert ev.match_count == 3


def test_extract_evidence_does_not_flag_legitimate_fix():
    """Real fix (no instanceof, no auth) should leave new fields off."""
    fd = _java(
        added=("if (cause == null) return null;",),
        context=("CauseAction cause = action.getAction(CauseAction.class);",),
    )
    commit = _commit("Fix NPE in cause lookup", (fd,))
    ev = _DETECTOR.extract_evidence(commit)
    assert ev.is_instanceof_guard is False
    assert ev.is_authorization_guard is False
    assert ev.match_count == 1
    assert _DETECTOR.score(ev) >= 0.7


# --- end-to-end: extract evidence + find matches ----------------------------
def test_extract_evidence_for_canonical_fix():
    """Canonical fix: guard added in existing method whose condition variable
    appears in the surrounding context — ``removeGlobals`` is a pre-existing
    field visible in the hunk window."""
    fd = _java(
        added=(
            "if (!removeGlobals) {",
            "return;",
            "}",
        ),
        context=("private void process() {", "// removeGlobals controls cleanup"),
    )
    commit = _commit("Fix: skip processing when globals are kept", (fd,))
    ev = _DETECTOR.extract_evidence(commit)
    assert ev.has_guard_added is True
    assert ev.cond_return_form is CondReturnKind.BARE_RETURN
    assert ev.is_pure_new_state is False
    assert _DETECTOR.score(ev) >= 0.7


def test_find_matches_reports_line_numbers():
    fd = _java(
        added=("if (foo == null) return null;",),
    )
    commit = _commit("Fix NPE in foo handler", (fd,))
    matches = _DETECTOR.find_matches(commit)
    assert len(matches) == 1
    assert matches[0].line_number == 10
    assert matches[0].construct is CondReturnKind.COMPACT_ONE_LINE


def test_find_matches_skips_test_files():
    fd_main = _java(
        added=("if (x == null) return;",),
        path="src/main/java/Foo.java",
    )
    fd_test = _java(
        added=("if (x == null) return;",),
        path="src/test/java/FooTest.java",
    )
    commit = _commit("fix", (fd_main, fd_test))
    matches = _DETECTOR.find_matches(commit)
    assert len(matches) == 1
    assert matches[0].file_path == "src/main/java/Foo.java"
