"""Clean literal editor text once, without narrowing Unicode expressions."""
def clean_text(value):
    if not isinstance(value, str):
        raise ValueError("Provide text for the editor")
    # Drop invalid transport controls and lone surrogates, preserving Unicode
    # punctuation, combining marks, variation selectors and joined emoji.
    value = "".join(c for c in value if (ord(c) >= 32 or c in "\t\n")
                    and not 0x7f <= ord(c) <= 0x9f
                    and not 0xd800 <= ord(c) <= 0xdfff
                    and ord(c) not in (0xfffe, 0xffff))
    if not 1 <= len(value) <= 256:
        raise ValueError("Use 1–256 characters of editor text")
    return value
