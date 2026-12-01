import re

from app.context_vars import user_profile_context_var


def append_user_ctx(prompt: str) -> str:
    """
    Prepend user profile context to a prompt if available.

    :param prompt: The original prompt string
    :return: The prompt with user profile context prepended if available, otherwise the original prompt
    """
    user_profile_context = user_profile_context_var.get()
    if user_profile_context:
        return user_profile_context + "\n\n" + prompt
    return prompt


def replace_placeholders_with_indent(template_string: str, **replacements: str) -> str:
    """
    Replace multiple placeholders in the template string with their corresponding replacements
    in a single pass, maintaining the indentation of each placeholder for multiline replacements
    and treating inserted values as literal text (never re-scanning them for placeholders).

    Lines starting with "///" after trimming are omitted from the final output.
    Use them to comment out lines in the prompt template string.

    :param template_string: The original template string containing placeholders
    :param replacements: Keyword arguments where keys are placeholders (without curly braces) and values are the replacement strings
    :return: The modified string with the placeholders replaced
    """
    pattern = re.compile(r'{(.*?)}')
    new_lines: list[str] = []

    for line in template_string.splitlines():
        # Skip commented-out lines before processing
        if line.strip().startswith("///"):
            continue

        result_parts: list[str] = []
        last_end = 0
        current_col = 0

        for match in pattern.finditer(line):
            marker = match.group(1)
            if marker not in replacements:
                continue

            prefix = line[last_end:match.start()]
            result_parts.append(prefix)
            current_col += len(prefix)

            replacement = replacements[marker]
            replacement_lines = replacement.splitlines() if replacement else [""]
            indent = " " * current_col
            result_parts.append(("\n" + indent).join(replacement_lines))

            if len(replacement_lines) > 1:
                current_col = len(indent) + len(replacement_lines[-1])
            else:
                current_col += len(replacement_lines[0])
            last_end = match.end()

        result_parts.append(line[last_end:])
        new_lines.append("".join(result_parts))

    return "\n".join(new_lines)
