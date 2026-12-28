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


def test_default_ends_ignore_unpunctuated_lines():
    lines = ["The sight of it", "", "left everyone frozen."]
    assert find_split_runs(lines) == []


def test_word_and_comma_endings_opt_in():
    lines = ["Text first.", "The sight of it", "left everyone frozen.",
             "Just as he turned to leave,", "the voice sounded again."]
    assert find_split_runs(lines, ("word",)) == [[1, 2]]
    assert find_split_runs(lines, ("comma",)) == [[3, 4]]
    assert find_split_runs(lines, ("word", "comma")) == [[1, 2], [3, 4]]


def test_dash_and_ellipsis_endings_never_split():
    lines = ["Then—", "who decreed it?", "It was just…", "what frustrated her."]
    assert find_split_runs(lines, ("quote", "word", "comma")) == []


def test_word_ending_ignores_footnote_marker_and_mixed_chain():
    lines = ['He said "go"', "and the wind[3]", "carried it,", "away."]
    assert find_split_runs(lines, ("word", "comma")) == [[1, 2, 3]]
    assert find_split_runs(lines, ("quote", "word", "comma")) == [[0, 1, 2, 3]]


def test_heading_line_zero_is_not_a_split():
    lines = ["Chapter 12 The Gate", "the wind rose."]
    assert find_split_runs(lines, ("word",)) == []


SPEECH = ['"At this stage,"', "", '"a martial artist recovers faster."']


def test_speech_split_is_opt_in():
    assert find_split_runs(SPEECH) == []
    assert find_split_runs(SPEECH, ("quote", "word", "comma")) == []
    assert find_split_runs(SPEECH, ("speech",)) == [[0, 2]]


def test_speech_split_variants():
    curly = ["“At this stage[2],” ", "“a martial artist recovers.”"]
    assert find_split_runs(curly, ("speech",)) == [[0, 1]]
    # After a comma the case doesn't matter; after a bare word it does.
    assert find_split_runs(['"In that battle,"', '"Lin Yuan won."'], ("speech",)) == [[0, 1]]
    assert find_split_runs(['"Let me show you"', '"what it means."'], ("speech",)) == [[0, 1]]
    # A full stop, a suspense break or chat lines are separate.
    for a, b in [('"Stop."', '"no."'), ('"Can I ask..."', '"what is it?"'),
                 ('"Why is it—"', '"that he left?"'), ('"Nice! +1"', '"Nice! +1"')]:
        assert find_split_runs([a, b], ("speech",)) == []


def test_speech_chain_with_tag():
    lines = ['"Tomorrow,"', '"all citizens,"', '"may log in,"', "he said."]
    assert find_split_runs(lines, ("speech", "quote")) == [[0, 1, 2, 3]]
    assert validate_merge(lines, '"Tomorrow, all citizens, may log in," he said.') is None


def test_validate_speech_drops_exactly_the_junction_pair():
    parts = [SPEECH[0], SPEECH[2]]
    assert validate_merge(parts, '"At this stage, a martial artist recovers faster."') is None
    assert validate_merge(parts, " ".join(parts)) == "quote marks changed"
    assert validate_merge(parts, "At this stage, a martial artist recovers faster.") == "quote marks changed"
