# truncate() returns text longer than the requested width

`textkit.truncate(text, width)` is documented to return at most `width` characters, suffix included.
Today it cuts the text to `width` characters and then appends the suffix, so the result is longer than `width`.

Expected:

- `truncate("hello world", 8)` returns `"hello..."` (8 characters).
- A custom suffix counts toward the width too.
- When `width` is smaller than the suffix, return the first `width` characters of the text with no suffix.
- Text that already fits is returned unchanged.

Fix it in `textkit/text.py`.
The tests in `tests/test_text.py` describe the behaviour, and `python -m pytest -q` must pass.
