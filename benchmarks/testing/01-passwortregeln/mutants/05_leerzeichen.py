def is_strong(pw: str) -> bool:
    return (
        len(pw) >= 12
        and any(c.isupper() for c in pw)
        and any(c.islower() for c in pw)
        and any(c.isdigit() for c in pw)
        and any(not c.isalnum() for c in pw)
    )
