"""Detector for the Defects4J ``missNullCheckP`` pattern.

The pattern fires when the commit adds a null comparison or
``Objects.requireNonNull``/``checkNotNull`` call. Six canonical forms are
recognised (guard_return, guard_throw, guard_block, ternary,
requireNonNull, guard_wrap). Two structural evidences are eliminatory:
presence of the null check and presence of a canonical form.

``guard_wrap`` is the negative-polarity sibling of ``guard_block``: instead
of exiting/branching when the value IS null (``if (x == null) ...``), it
wraps the previously-unprotected logic in ``if (x != null) { ... }`` so it
only runs when the value is present. Defects4J Dissection catalogues this
shape as a separate label (``missNullCheckN``); we fold it into this
detector's 6th construct because the intent — protect an existing use
against NPE — is identical, just inverted control flow.

All weights and regexes for this pattern live in this single file so that
adding or modifying another pattern never touches this one.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import ClassVar, Sequence

from .. import config
from ..models import Commit, ConfidenceLevel, FileDiff, Match, NullCheckKind
from .base import BaseEvidence, PatternDetector


# ============================================================================
# Pattern-specific weights
# ============================================================================
# Calibrated empirically on the 18 reachable Defects4J missNullCheckP bugs.
# See ARCHITECTURE.md and CHANGELOG.md for the calibration rationale.

W_NULL_CHECK_ADDED = 0.50          # eliminatory
W_CANONICAL_CONSTRUCT = 0.25        # eliminatory
W_FIX_REPLACES_USE = 0.15           # strong positive
W_VAR_USED_BEFORE = 0.05            # weak positive (context-only check)
W_BUGFIX_MESSAGE = 0.05             # very weak (commit messages lie)
PENALTY_ADDS_NEW_METHOD = 0.20      # subtracted after positives
PENALTY_REFACTOR_OR_MIGRATION = 0.15  # commit is a migration/dependency bump, not a targeted fix

DEFAULT_MIN_SCORE = config.DEFAULT_MIN_SCORE
SCORE_LOW_MAX = config.SCORE_LOW_MAX
SCORE_MEDIUM_MAX = config.SCORE_MEDIUM_MAX
LARGE_DIFF_LINES = config.LARGE_DIFF_LINES


# ============================================================================
# Regex catalogue — the structural mask
# ============================================================================
# Match "<expr> == null" or "null == <expr>", where <expr> may be a bare
# identifier, an indexed access (a[i]), member access (a.b.c), or method
# call (a.b()).
# Optional / nonNull API forms — null protection without a direct ``== null``
# comparison. ``Optional.ofNullable(x)`` wraps a possibly-null value; calling
# it in a fix replaces a direct dereference that would have thrown NPE.
# ``Objects.nonNull`` and ``Objects::nonNull`` serve the same gate-keeping role
# in stream filters and conditional expressions.
_OPTIONAL_WRAP = re.compile(
    r"\bOptional\.ofNullable\s*\("
    r"|\bObjects\.nonNull\s*\("
    r"|\bObjects::nonNull\b"
)

_NULL_COMPARISON = re.compile(
    r"(?:\w+\s*\([^)]*\)|\w+(?:\s*\[[^\]]*\]|\s*\.\w+)*)\s*==\s*null"
    r"|null\s*==\s*(?:\w+\s*\([^)]*\)|\w+(?:\s*\[[^\]]*\]|\s*\.\w+)*)"
)
_REQUIRE_NON_NULL = re.compile(r"\b(?:Objects\.requireNonNull|checkNotNull)\s*\(")
_GUARD_RETURN = re.compile(r"==\s*null\b.*\breturn\b", re.DOTALL)
_GUARD_THROW = re.compile(r"==\s*null\b.*\bthrow\b", re.DOTALL)
_TERNARY = re.compile(r"==\s*null\s*\?")

# Negative-polarity guard: "if (<expr> != null) { ... }" wrapping existing
# logic instead of exiting early on null (Defects4J Dissection's sibling
# label is missNullCheckN). Anchored to an ``if (`` opener — rather than a
# bare token search for "!= null" anywhere in the line — because "!= null"
# alone is the single most common Java idiom (loop conditions, while-guards,
# assertions) and would otherwise flood the detector with unrelated matches.
_IF_NOT_NULL_GUARD = re.compile(
    r"\bif\s*\([^()]*?"
    r"(?:(?:\w+\s*\([^)]*\)|\w+(?:\s*\[[^\]]*\]|\s*\.\w+)*)\s*!=\s*null"
    r"|null\s*!=\s*(?:\w+\s*\([^)]*\)|\w+(?:\s*\[[^\]]*\]|\s*\.\w+)*))"
)

# Variable name extracted from "<expr> == null" or "null == <expr>".
_VAR_FROM_NULL_CMP = re.compile(
    r"(?:^|[^\w.])(\w+)(?:\s*\[[^\]]*\]|\s*\.\w+(?:\s*\([^)]*\))?)*\s*==\s*null\b"
    r"|\bnull\s*==\s*(\w+)\b"
)
# Variable name extracted from the same "if (<expr> != null)" shape matched
# by ``_IF_NOT_NULL_GUARD``, used by the variable-context heuristics below.
_VAR_FROM_NOT_NULL_IF = re.compile(
    r"\bif\s*\([^()]*?(\w+)(?:\s*\[[^\]]*\]|\s*\.\w+(?:\s*\([^)]*\))?)*\s*!=\s*null\b"
    r"|\bif\s*\([^()]*?null\s*!=\s*(\w+)\b"
)
_VAR_FROM_REQUIRE = re.compile(
    r"\brequireNonNull\s*\(\s*(\w+)|\bcheckNotNull\s*\(\s*(\w+)"
)

# Method declaration with a *captured* parameter list. The capture group
# ``params`` carries the full text inside the parens so we can extract the
# parameter names with :func:`_extract_param_names`.
# Constructors look identical to methods to the parser (modifiers + name +
# parens), so the same regex catches both.
_METHOD_DECL_WITH_PARAMS = re.compile(
    r"\b(?:public|private|protected)\s+"
    r"(?:static\s+|final\s+|abstract\s+|synchronized\s+)*"
    r"(?:[\w<>\[\],\s?]+?\s+)?\w+\s*\((?P<params>[^)]*)\)\s*"
    r"(?:throws\s+[\w,\s]+)?\s*\{?"
)


# ============================================================================
# Pattern-specific evidence
# ============================================================================
@dataclass(frozen=True, kw_only=True)
class NullCheckEvidence(BaseEvidence):
    """Evidences specific to ``missNullCheckP``.

    ``is_defensive_param_check`` replaces the v0.2.0/v0.3.1
    ``adds_new_method_declaration`` filter. It is a refinement based on the
    Defensive Programming literature (Meyer 1992, Pan et al. 2009): a null
    check added in a freshly declared method, on a *parameter* of that
    method, is canonical defensive coding rather than a bug fix. The same
    pure-addition with a null check on a *local* variable, field, or method
    return is treated as a legitimate fix (no penalty).

    ``is_refactor_or_migration`` flags commits whose message indicates a
    large-scale refactoring, dependency update, or codebase migration rather
    than a targeted bug fix. The null checks found in these commits are
    typically side-effects of the broader change, not intentional repairs.
    """

    has_null_check_added: bool
    null_check_construct: NullCheckKind
    is_defensive_param_check: bool
    is_refactor_or_migration: bool


# ============================================================================
# Pure functions (regex-level)
# ============================================================================
def classify_line(line: str, *, neighbours: Sequence[str] = ()) -> NullCheckKind:
    """Classify a single added line into a :class:`NullCheckKind`."""
    haystack = " ".join((line, *neighbours))
    if _REQUIRE_NON_NULL.search(line):
        return NullCheckKind.REQUIRE_NON_NULL
    if _OPTIONAL_WRAP.search(line):
        return NullCheckKind.OPTIONAL_WRAP
    if _TERNARY.search(line):
        return NullCheckKind.TERNARY
    if _NULL_COMPARISON.search(line):
        if _GUARD_THROW.search(haystack):
            return NullCheckKind.GUARD_THROW
        if _GUARD_RETURN.search(haystack):
            return NullCheckKind.GUARD_RETURN
        return NullCheckKind.GUARD_BLOCK
    if _IF_NOT_NULL_GUARD.search(line):
        return NullCheckKind.GUARD_WRAP
    return NullCheckKind.NONE


def detect_null_check(added_lines: Sequence[str]) -> NullCheckKind:
    """Classify the aggregate added lines into a :class:`NullCheckKind`."""
    joined = " ".join(added_lines)
    if _REQUIRE_NON_NULL.search(joined):
        return NullCheckKind.REQUIRE_NON_NULL
    if _OPTIONAL_WRAP.search(joined):
        return NullCheckKind.OPTIONAL_WRAP
    if _TERNARY.search(joined):
        return NullCheckKind.TERNARY
    if _NULL_COMPARISON.search(joined):
        if _GUARD_THROW.search(joined):
            return NullCheckKind.GUARD_THROW
        if _GUARD_RETURN.search(joined):
            return NullCheckKind.GUARD_RETURN
        return NullCheckKind.GUARD_BLOCK
    if _IF_NOT_NULL_GUARD.search(joined):
        return NullCheckKind.GUARD_WRAP
    return NullCheckKind.NONE


def has_null_check_added(added_lines: Sequence[str]) -> bool:
    return detect_null_check(added_lines) is not NullCheckKind.NONE


def variable_used_before(file_diff: FileDiff) -> bool:
    candidates = _variables_protected_by_null_check(file_diff.added_lines)
    if not candidates:
        return False
    haystack = (
        " ".join(file_diff.context_lines)
        + " "
        + " ".join(file_diff.removed_lines)
    )
    return any(re.search(rf"\b{re.escape(v)}\b", haystack) for v in candidates)


def fix_replaces_existing_use(file_diff: FileDiff) -> bool:
    candidates = _variables_protected_by_null_check(file_diff.added_lines)
    if not candidates:
        return False
    removed_text = " ".join(file_diff.removed_lines)
    if not removed_text.strip():
        return False
    return any(re.search(rf"\b{re.escape(v)}\b", removed_text) for v in candidates)


def is_defensive_param_check(file_diff: FileDiff) -> bool:
    """True when the null check is a defensive-programming boundary guard.

    Concretely: the file is a pure addition (no removed lines) AND it
    declares a method whose parameter list contains the variable that the
    null check protects. This is the canonical "Introduce Assertion" pattern
    (Fowler, *Refactoring*) applied at the method boundary, classified by
    Meyer (1992) as a precondition responsibility, not a fix.

    Returns False — i.e. the file looks like a *real* fix — when:

    - The file has any removed lines (it was modifying existing logic) AND
      GitHub's own file status does not confirm the file is brand new.
    - It does not declare any method.
    - The null-protected variable is NOT in the parameter list of any new
      method (i.e. it is a local, field, or call result — handled inside
      the method body, classified as a missing-null-check repair).

    ``file_diff.status == "added"`` is GitHub's authoritative classification
    for "this file did not exist before the commit". It is strictly more
    reliable than the ``removed_lines`` proxy alone: a brand-new file can
    never contain a pre-existing vulnerable use, so the defensive-check
    logic below should still run even in the (normally impossible, but
    parser-edge-case) situation where ``removed_lines`` is non-empty for a
    file GitHub reports as newly added.
    """
    if file_diff.removed_lines and file_diff.status != "added":
        return False

    new_method_params: set[str] = set()
    for line in file_diff.added_lines:
        for match in _METHOD_DECL_WITH_PARAMS.finditer(line):
            new_method_params.update(_extract_param_names(match.group("params")))
    if not new_method_params:
        return False

    protected = _variables_protected_by_null_check(file_diff.added_lines)
    return any(name in new_method_params for name in protected)


def _extract_param_names(params_text: str) -> set[str]:
    """Return the set of parameter names declared inside a Java param list.

    Handles the practical quirks of Java method signatures: generics
    (``Map<String, Object> data``), annotations (``@NotNull String foo``),
    ``final`` modifiers, and varargs (``String... args``). The strategy is
    to strip these surface decorations, split on commas, and take the
    rightmost identifier of each segment as the parameter name.
    """
    if not params_text or not params_text.strip():
        return set()
    # Strip generic argument lists first so commas inside them do not
    # split parameters (``Map<String, Object> data`` would otherwise become
    # ``Map<String`` and ``Object> data``).
    cleaned = re.sub(r"<[^>]*>", "", params_text)
    names: set[str] = set()
    for piece in cleaned.split(","):
        piece = piece.strip()
        if not piece:
            continue
        # Strip annotations (``@NotNull(...)`` or ``@NotNull``).
        piece = re.sub(r"@\w+(?:\([^)]*\))?\s*", "", piece)
        # Strip leading ``final``.
        piece = re.sub(r"^final\s+", "", piece)
        tokens = re.findall(r"\b[A-Za-z_]\w*\b", piece)
        if tokens:
            names.add(tokens[-1])
    return names


def is_bugfix_message(message: str) -> bool:
    if not message:
        return False
    lower = message.lower()
    return any(kw in lower for kw in config.BUGFIX_KEYWORDS)


def is_refactor_message(message: str) -> bool:
    """True when the commit message suggests a migration, dependency bump, or
    large-scale refactor rather than a targeted bug fix."""
    if not message:
        return False
    lower = message.lower()
    return any(kw in lower for kw in config.REFACTOR_KEYWORDS)


def diff_size_lines(files: Sequence[FileDiff]) -> int:
    return sum(len(f.added_lines) + len(f.removed_lines) for f in files)


def touches_test_files_only(files: Sequence[FileDiff]) -> bool:
    if not files:
        return False
    return all(_is_test_path(f.path) for f in files)


# ============================================================================
# Detector class
# ============================================================================
class MissNullCheckPDetector(PatternDetector):
    """Detector for the ``missNullCheckP`` Defects4J pattern."""

    name: ClassVar[str] = "missNullCheckP"
    description: ClassVar[str] = (
        "Adição de verificação de valor vazio ausente "
        "(causa de NullPointerException)"
    )

    def extract_evidence(self, commit: Commit) -> NullCheckEvidence:
        java_files = tuple(f for f in commit.files if f.path.endswith(".java"))
        production_files = tuple(f for f in java_files if not _is_test_path(f.path))
        target_files = production_files

        all_added = tuple(line for f in target_files for line in f.added_lines)

        construct = detect_null_check(all_added)
        null_check = construct is not NullCheckKind.NONE
        var_used_before = any(variable_used_before(f) for f in target_files)
        replaces_use = any(fix_replaces_existing_use(f) for f in target_files)
        defensive_param = any(is_defensive_param_check(f) for f in target_files)
        bugfix = is_bugfix_message(commit.message)
        refactor = is_refactor_message(commit.message)
        size = diff_size_lines(commit.files)
        tests_only = touches_test_files_only(commit.files)

        return NullCheckEvidence(
            has_null_check_added=null_check,
            null_check_construct=construct,
            fix_replaces_existing_use=replaces_use,
            var_was_used_before=var_used_before,
            is_defensive_param_check=defensive_param,
            is_refactor_or_migration=refactor,
            is_likely_bugfix=bugfix,
            diff_size_lines=size,
            touches_test_files_only=tests_only,
        )

    def score(self, evidence: BaseEvidence) -> float:
        if not isinstance(evidence, NullCheckEvidence):
            raise TypeError(
                f"{type(self).__name__} requires NullCheckEvidence, "
                f"got {type(evidence).__name__}"
            )
        if not evidence.has_null_check_added:
            return 0.0
        if evidence.null_check_construct is NullCheckKind.NONE:
            return 0.0

        total = W_NULL_CHECK_ADDED + W_CANONICAL_CONSTRUCT
        if evidence.fix_replaces_existing_use:
            total += W_FIX_REPLACES_USE
        if evidence.var_was_used_before:
            total += W_VAR_USED_BEFORE
        if evidence.is_likely_bugfix:
            total += W_BUGFIX_MESSAGE
        if evidence.is_defensive_param_check:
            total -= PENALTY_ADDS_NEW_METHOD
        if evidence.is_refactor_or_migration:
            total -= PENALTY_REFACTOR_OR_MIGRATION
        total = max(0.0, min(1.0, total))
        return round(total, 4)

    def confidence_level(self, score_value: float, evidence: BaseEvidence) -> ConfidenceLevel:
        if score_value < SCORE_LOW_MAX:
            return "low"
        if score_value < SCORE_MEDIUM_MAX:
            return "medium"
        if evidence.diff_size_lines > LARGE_DIFF_LINES:
            return "medium"
        if evidence.touches_test_files_only:
            return "medium"
        return "high"

    def find_matches(self, commit: Commit) -> tuple[Match, ...]:
        matches: list[Match] = []
        for file_diff in commit.files:
            if not file_diff.path.endswith(".java"):
                continue
            if _is_test_path(file_diff.path):
                continue
            lines_with_lineno = file_diff.added_with_lineno
            for index, (lineno, text) in enumerate(lines_with_lineno):
                neighbours = tuple(
                    t for _, t in lines_with_lineno[index + 1 : index + 3]
                )
                kind = classify_line(text, neighbours=neighbours)
                if kind is NullCheckKind.NONE:
                    continue
                matches.append(
                    Match(
                        file_path=file_diff.path,
                        line_number=lineno,
                        construct=kind,
                        snippet=text,
                    )
                )
        return tuple(matches)


# ============================================================================
# Helpers
# ============================================================================
def _variables_protected_by_null_check(added_lines: Sequence[str]) -> tuple[str, ...]:
    found: list[str] = []
    for line in added_lines:
        for m in _VAR_FROM_NULL_CMP.finditer(line):
            name = m.group(1) or m.group(2)
            if name:
                found.append(name)
        for m in _VAR_FROM_REQUIRE.finditer(line):
            name = m.group(1) or m.group(2)
            if name:
                found.append(name)
        for m in _VAR_FROM_NOT_NULL_IF.finditer(line):
            name = m.group(1) or m.group(2)
            if name:
                found.append(name)
    seen: set[str] = set()
    unique: list[str] = []
    for v in found:
        if v not in seen:
            seen.add(v)
            unique.append(v)
    return tuple(unique)


def _is_test_path(path: str) -> bool:
    return any(marker in path for marker in config.JAVA_TEST_PATH_MARKERS)
