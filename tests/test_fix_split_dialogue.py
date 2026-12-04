from fix_split_dialogue import find_split_runs, splice, validate_merge


def test_detects_tag_split_across_blank():
    lines = ['"Hurry up!"', "", "he shouted.", "", "Next paragraph."]
    assert find_split_runs(lines) == [[0, 2]]


def test_capital_start_is_not_a_split():
    lines = ['"Hurry up!"', "", "He shouted."]
    assert find_split_runs(lines) == []


def test_footnote_marker_after_quote_still_detected():
    lines = ['thus am I my Buddha[2],"', "", "had she truly seen herself."]
    assert find_split_runs(lines) == [[0, 2]]


def test_chain_becomes_one_run():
    lines = ['"Hi,"', "", 'he said, "come here,"', "", "she replied."]
    assert find_split_runs(lines) == [[0, 2, 4]]


def test_structural_lines_skipped():
    lines = ['| "a" |', "", "b row", '"x"', "", "- item"]
    assert find_split_runs(lines) == []


def test_validate_accepts_punctuation_and_reorder():
    parts = ['"This is worlds apart. You need to appreciate it."', "the two said."]
    assert validate_merge(parts, '"This is worlds apart. You need to appreciate it," the two said.') is None
    assert validate_merge(parts, 'The two said, "This is worlds apart. You need to appreciate it."') is None


def test_validate_rejects_lost_or_added_words():
    parts = ['"All right."', "he said."]
    assert "words changed" in validate_merge(parts, '"All right," he said quietly.')
    assert "words changed" in validate_merge(parts, '"Right," he said.')


def test_validate_rejects_marker_and_quote_changes():
    assert validate_merge(['"Buddha[2],"', "she said."], '"Buddha," she said.') == "footnote markers changed"
    assert validate_merge(['"Go!"', "he said."], "Go! he said.") == "quote marks changed"
    assert validate_merge(['"Go!"', "he said."], '"Go!"\nhe said.') == "multi-line text"


def test_splice_removes_blank_separators_and_keeps_rest():
    lines = ["a", '"x"', "", "y.", "", '"p"', "", "q.", "z"]
    out = splice(lines, [([1, 3], '"x" y.'), ([5, 7], '"p" q.')])
    assert out == ["a", '"x" y.', "", '"p" q.', "z"]
