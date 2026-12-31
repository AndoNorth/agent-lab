"""The repair note of a session that writes files: it names only the files that were refused."""


def refusal_note(errors: dict[str, list[str]]) -> str:
    lines = [f"- {name}: {e}" for name, errs in errors.items() for e in errs]
    names = ", ".join(f".factory/out/{n}" for n in errors)
    return (
        "Your earlier files were refused:\n"
        + "\n".join(lines)
        + f"\nRewrite only {names}. Every other file you wrote was accepted: leave it as it is. "
        "Read the refused file first, then write it again with the errors fixed."
    )
