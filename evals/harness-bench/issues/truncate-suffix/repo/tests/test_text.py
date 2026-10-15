from textkit import truncate, word_count


def test_word_count():
    assert word_count("a b  c") == 3


def test_truncate_short_text_unchanged():
    assert truncate("hi", 8) == "hi"
    assert truncate("exactly8", 8) == "exactly8"


def test_truncate_result_never_exceeds_width():
    assert truncate("hello world", 8) == "hello..."
    assert len(truncate("hello world", 8)) == 8


def test_truncate_custom_suffix():
    assert truncate("hello world", 7, suffix="~") == "hello ~"


def test_truncate_width_smaller_than_suffix():
    assert truncate("hello", 2) == "he"
    assert truncate("hello", 0) == ""
