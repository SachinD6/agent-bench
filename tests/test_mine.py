from harness.mine import (
    Candidate,
    changed_test_functions,
    classify_candidate,
    sanitize_issue_text,
    select_pass_to_pass,
)

LONG_BODY = (
    "Running the command with an empty value raises a crash and prints a "
    "wrong error message instead of a clean failure. The traceback shows "
    "the parser blowing up on the empty input from the terminal."
)


def _candidate(title="Fix crash on empty value", body=LONG_BODY, **overrides):
    fields = {
        "repo": "pallets/click",
        "pr_number": 1,
        "title": title,
        "body": body,
        "url": "https://github.com/pallets/click/pull/1",
        "merged_at": "2026-01-01T00:00:00Z",
        "merge_commit": "a" * 40,
        "base_commit": "b" * 40,
        "test_files": ("tests/test_core.py",),
        "source_files": ("src/click/core.py",),
    }
    fields.update(overrides)
    return Candidate(**fields)


def test_sanitize_removes_html_comments_and_checkbox_template():
    body = (
        "<!-- maintainer note -->\n"
        "The parser crashes on empty input.\n"
        "- [ ] I read the contributing guide\n"
        "- [x] Tests pass locally\n"
        "\n\n\n"
        "It should print a clean error instead."
    )
    cleaned = sanitize_issue_text(body, "Fallback title")
    assert "maintainer note" not in cleaned
    assert "contributing guide" not in cleaned
    assert "crashes on empty" in cleaned
    assert "\n\n\n" not in cleaned


def test_sanitize_falls_back_to_title_when_body_empty():
    assert sanitize_issue_text("", "A clear title") == "A clear title"
    assert sanitize_issue_text(None, "A clear title") == "A clear title"


def test_changed_test_functions_picks_new_and_changed():
    base = (
        "def test_same():\n    assert True\n"
        "def test_old():\n    assert 1 == 1\n"
        "class TestGroup:\n"
        "    def test_kept(self):\n        assert True\n"
        "    def test_method(self):\n        assert 1 == 1\n"
    )
    fix = (
        "def test_same():\n    assert True\n"
        "def test_old():\n    assert 1 == 2\n"
        "def test_brand_new():\n    assert True\n"
        "class TestGroup:\n"
        "    def test_kept(self):\n        assert True\n"
        "    def test_method(self):\n        assert 2 == 2\n"
        "    def helper(self):\n        assert False\n"
    )
    assert changed_test_functions(base, fix) == (
        "test_old",
        "test_brand_new",
        "TestGroup.test_method",
    )


def test_select_pass_to_pass_picks_nearest_unchanged():
    base_src = (
        "def test_far():\n    assert True\n\n"
        "def test_near():\n    assert True\n\n"
        "def test_target():\n    assert 1 == 1\n\n"
        "def test_changed_elsewhere():\n    assert 1 == 1\n"
    )
    fix_src = (
        "def test_far():\n    assert True\n\n"
        "def test_near():\n    assert True\n\n"
        "def test_target():\n    assert 1 == 2\n\n"
        "def test_changed_elsewhere():\n    assert 1 == 1\n"
    )
    picked = select_pass_to_pass(
        {"tests/test_x.py": base_src},
        {"tests/test_x.py": fix_src},
        {"tests/test_x.py": ("test_target",)},
        limit=1,
    )
    assert picked == ("tests/test_x.py::test_near",)


def test_select_pass_to_pass_skips_changed_and_absent():
    base_src = "def test_a():\n    assert True\n"
    fix_src = (
        "def test_a():\n    assert True\n"
        "def test_new():\n    assert True\n"
        "def test_target():\n    assert 1 == 2\n"
    )
    picked = select_pass_to_pass(
        {"tests/test_x.py": base_src},
        {"tests/test_x.py": fix_src},
        {"tests/test_x.py": ("test_target",)},
    )
    assert picked == ("tests/test_x.py::test_a",)


def test_classify_rejects_docs_only():
    candidate = _candidate(
        title="Update docs for the new option",
        source_files=(),
        test_files=(),
    )
    assert classify_candidate(candidate) == "docs_only"


def test_classify_rejects_no_test_change():
    candidate = _candidate(test_files=())
    assert classify_candidate(candidate) == "no_source_or_test_change"


def test_classify_rejects_non_bugfix_title():
    candidate = _candidate(
        title="Add a brand new option",
        body="This change adds a nice new feature for users to enjoy daily.",
    )
    assert classify_candidate(candidate) == "title_not_bugfix"


def test_classify_rejects_unclear_description():
    candidate = _candidate(title="Fix crash", body="It broke.")
    assert classify_candidate(candidate) == "unclear_description"


def test_classify_accepts_normal_bugfix():
    assert classify_candidate(_candidate()) is None
