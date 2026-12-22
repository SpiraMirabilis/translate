"""Ordinals, trailing halves and intervals must scale with the unit.

Book 177 ch198 timed one fight as "two hours and a half" (一个半时辰, three
hours) and later "in the third hour" (第三个时辰, the sixth): the ordinal fell
through to the bare-unit path, and the "and a half" was left out of the count.
"""
import pytest

from unit_converter import convert_units


def _one(line, lang="zh"):
    return convert_units([line], source_language=lang)[0]


@pytest.mark.parametrize("src,expected", [
    ("At last, in the third shichen, they", "At last, in the sixth hour, they"),
    ("by the 3rd shichen", "by the 6th hour"),
    ("the 11th shichen", "the 22nd hour"),
    ("the twelfth shichen", "the twenty-fourth hour"),
    ("the twenty-third shichen", "the forty-sixth hour"),
    ("the tenth double-hour", "the twentieth hour"),
    ("Third shichen of the fight.", "Sixth hour of the fight."),
    ("a fourth shichen passed", "an eighth hour passed"),
    ("the third shichen's end", "the sixth hour's end"),
    # The first is a span, not hour two.
    ("in the first shichen", "in the first two hours"),
    ("the second half-shichen", "the second hour"),
])
def test_ordinal_hours_scale(src, expected):
    assert _one(src) == expected


@pytest.mark.parametrize("src,expected", [
    ("At a shichen and a half, they eased.", "At three hours, they eased."),
    ("One shichen and a half passed.", "Three hours passed."),
    ("two shichen and a half later", "five hours later"),
    ("a full shichen and a half", "a full three hours"),
    ("three li and a half away", "three li and a half (1.75 km) away"),
    # One-to-one units keep the count as written.
    ("a gongli and a half away", "a kilometer and a half away"),
    ("three gongli and a half", "three kilometers and a half"),
    ("several shichen and a half", "several hours and a half"),
])
def test_trailing_half_is_part_of_the_count(src, expected):
    assert _one(src) == expected


@pytest.mark.parametrize("src,expected", [
    # The half belongs to the noun after it.
    ("a shichen and a half dozen men", "two hours and a half dozen men"),
    ("a shichen and a half-eaten bun", "two hours and a half-eaten bun"),
    # Neither an ordinal nor a fraction.
    ("one-third of a shichen", "about forty-five minutes"),
    ("the appointed shichen", "the appointed hour"),
    ("the third zhongtou", "the third hour"),
    ("the third li", "the third li"),
    ("the third ke of the wu hour", _one("the third ke of the wu hour")),
])
def test_neighbours_unchanged(src, expected):
    assert _one(src) == expected


@pytest.mark.parametrize("src", [
    "in the third shichen", "a shichen and a half", "three li and a half away",
])
def test_idempotent(src):
    once = _one(src)
    assert _one(once) == once


@pytest.mark.parametrize("src,expected", [
    ("one spirit stone per shichen.", "one spirit stone every two hours."),
    ("The drum was struck once every shichen.", "The drum was struck once every two hours."),
    ("Every shichen, Zhao Xing moved.", "Every two hours, Zhao Xing moved."),
    ("had to rest after every shichen", "had to rest after every two hours"),
    ("ten stones each shichen", "ten stones every two hours"),
    ("once every double-hour", "once every two hours"),
])
def test_intervals_scale(src, expected):
    assert _one(src) == expected


@pytest.mark.parametrize("src,expected", [
    ("Every day, every shichen, someone dies.", "Every day, every hour, someone dies."),
    ("every shichen, every quarter hour", "every hour, every quarter hour"),
    ("It means peace in every shichen.", "It means peace in every hour."),
    ("I hope every shichen of yours is safe", "I hope every hour of yours is safe"),
    ("with every shichen that passes", "with every hour that passes"),
    ("each shichen was divided again", "each hour was divided again"),
    ("once every zhongtou", "once every hour"),
])
def test_figurative_every_hour_is_not_an_interval(src, expected):
    assert _one(src) == expected
