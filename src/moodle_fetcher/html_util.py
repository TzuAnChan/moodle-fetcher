from markdownify import markdownify


def html_to_markdown(html: str | None) -> str:
    if not html:
        return ""
    text = markdownify(html, heading_style="ATX").strip()
    # markdownify 常常留下大量連續空行，收斂成最多一個空行
    lines = [line.rstrip() for line in text.splitlines()]
    result = []
    blank = False
    for line in lines:
        if line == "":
            if not blank:
                result.append(line)
            blank = True
        else:
            result.append(line)
            blank = False
    return "\n".join(result).strip()
