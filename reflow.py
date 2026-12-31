"""Join likely physical wraps in Chinese question text at the Web output boundary."""

import re
from string import ascii_letters

_HAN = re.compile(r"[\u3400-\u9fff]")
_ITEM = re.compile(
    r"(?:[（(][\d一二三四五六七八九十]+[）)]|[①-⑳]|第[\d一二三四五六七八九十]+[题问]|"
    r"[一二三四五六七八九十]+、|(?:\d+|[A-Z])(?:[、)）]|[.．](?!\d)|\s)|[-+*]\s|[•●▪])"
)
_BLOCK = re.compile(r"[>#＞]|`|~~~|\$\$|\\\[|\\begin\{|(?:[-*=]\s*){3,}$")
_VERSE = re.compile(r"([\u3400-\u9fff]{5}|[\u3400-\u9fff]{7})"
                    r"(?:[，,](?:[\u3400-\u9fff]{5}|[\u3400-\u9fff]{7}))?[，。！？,!?；]?")
_SPACE = " \t\u3000"


def _prose_lines(lines: list[str]):
    """Yield trimmed candidates; an empty candidate blocks joining on either side."""
    closing = None
    for raw in lines:
        line = raw.strip(_SPACE)
        if closing:
            if line.startswith(closing):
                closing = None
            yield ""
            continue
        if line.startswith(("```", "~~~")):
            closing = line[:3]
        elif line.startswith(r"\begin{") and r"\end{" not in line:
            closing = r"\end{"
        elif line in ("$$", r"\["):
            closing = "$$" if line == "$$" else r"\]"
        if (closing or not line or raw.startswith(("    ", "\t", "　　")) or _BLOCK.match(line)
                or "|" in line or "\t" in line or "　　" in line or "  " in line
                or (line.startswith("$") and line.endswith("$"))
                or (not _HAN.search(line) and not re.fullmatch(r"[a-zA-Z0-9_，。．、？！,.()（）%％]+", line))):
            yield ""
        else:
            yield line


def _join(left: str, right: str) -> bool:
    if not left or not right or _ITEM.match(right) or left.endswith(("\\", "：", ":", "<br>", "<br/>", "<br />")):
        return False
    if right.startswith("{{fig:") or re.search(r"\{\{fig:\d+\}\}$", left):
        return False
    if not (_HAN.search(left) or _HAN.search(right)):
        return False
    # Keep short complete lines and parallel five/seven-character verse distinct.
    if len(left) < 12 and left[-1] in "。．！？!?；;":
        return False
    verse = _VERSE.fullmatch(left)
    other = _VERSE.fullmatch(right)
    return not (verse and other and len(verse[1]) == len(other[1]))


def reflow_text(text):
    if not isinstance(text, str) or ("\n" not in text and "\r" not in text):
        return text
    # Keep the original separators and indentation everywhere except joined edges.
    parts = re.split(r"(\r\n?|\n)", text)
    left = ""
    for index, right in enumerate(_prose_lines(parts[::2])):
        pos = index * 2
        if _join(left, right) and not parts[pos - 2].endswith("  "):
            parts[pos - 2] = parts[pos - 2].rstrip(_SPACE)
            parts[pos] = parts[pos].lstrip(_SPACE)
            # Neither fuse English words nor turn adjacent inline math into a $$ delimiter.
            space = (left[-1] in ascii_letters and right[0] in ascii_letters) or left[-1] == right[0] == "$"
            parts[pos - 1] = " " if space else ""
        left = right
    return "".join(parts)


def _fields(item: dict, stem: str, options: str) -> dict:
    result = item.copy()
    if stem in item:
        result[stem] = reflow_text(item[stem])
    if isinstance(item.get(options), list):
        result[options] = [reflow_text(value) for value in item[options]]
    return result


def web_result(row):
    """Copy only question text containers, tolerating incomplete legacy rows."""
    if not isinstance(row, dict) or not isinstance(row.get("questions"), list):
        return row
    questions = []
    for item in row["questions"]:
        if isinstance(item, dict):
            item = _fields(item, "stem", "options")
            if isinstance(item.get("display"), dict):
                item["display"] = _fields(item["display"], "stem_md", "options_md")
        questions.append(item)
    return {**row, "questions": questions}
