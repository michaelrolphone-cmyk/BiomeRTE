"""Literal editor text, without application-imposed content limits."""
def sanitize_text(value):
    if not isinstance(value, str):
        raise ValueError("Provide text for the editor")
    return "".join(c for c in value if (ord(c) >= 32 or c in "\t\n\r")
                   and not 0x7f <= ord(c) <= 0x9f
                   and not 0xd800 <= ord(c) <= 0xdfff
                   and ord(c) not in (0xfffe, 0xffff))

def clean_text(value):
    value = sanitize_text(value)
    if not value:
        raise ValueError("Provide text for the editor")
    return value
