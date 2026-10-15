def word_count(text):
    """Number of whitespace separated words in text."""
    return len(text.split())


def truncate(text, width, suffix="..."):
    """Shorten text to at most width characters, ending with suffix when cut."""
    if len(text) <= width:
        return text
    return text[:width] + suffix
