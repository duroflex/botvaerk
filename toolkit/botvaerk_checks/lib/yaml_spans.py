"""Where each value of a workflow, action or JSON file stands in the text, so that it can be changed in place (#541).

A small reader of YAML in block and flow style (JSON is flow style). A map comes back as a dict, a list as a list and
every other value as a `Scalar` with the offsets of its text inside the quotes. The rule: a value it cannot place means
it cannot read the file. Anchors, tags, a value that goes on over lines, tabs, a second document or anything else it is
unsure of raises `Unreadable`, and the caller then leaves the file alone. Standard library only."""
import re

_QUOTED = re.compile(r"""'(?:[^'\n]|'')*'|"(?:[^"\\\n]|\\.)*\"""")
_KEY = re.compile(r"""(%s|[^\s'"\-?{\[&*!#|>%%@`](?:(?![ \t]#)[^\n])*?|-(?=\S)(?:(?![ \t]#)[^\n])*?)[ ]*:(?=\s|$)""" % _QUOTED.pattern)
_FLOW_PLAIN = re.compile(r"""(?:[^,\[\]{}\n#:]|:(?![\s,\[\]{}])|(?<!\s)#)*""")


class Unreadable(ValueError):
    pass


class Scalar:
    def __init__(self, text, start, end):
        self.value, self.start, self.end = text[start:end], start, end

    def __repr__(self):
        return f"Scalar({self.value!r})"


class _Reader:
    def __init__(self, text):
        self.text, self.i = text, 1 if text.startswith("\ufeff") else 0
        self.tabs = text.lstrip("\ufeff \t\r\n")[:1] in ("{", "[")  # JSON may be indented with tabs, YAML blocks may not

    def column(self):
        return self.i - max(self.text.rfind("\n", 0, self.i) + 1, 1 if self.text.startswith("\ufeff") else 0)

    def skip(self):
        """Moves to the next character that is not space or comment. False at the end."""
        while True:
            m = re.compile(r"(?:[ \t\r\n]|(?<![^\s\[\]{},])#[^\n]*)*").match(self.text, self.i)
            line = self.text[self.text.rfind("\n", 0, m.end()) + 1:m.end()]
            if "\t" in line and not line.strip() and not self.tabs:
                raise Unreadable("tab indentation")
            self.i = m.end()
            return self.i < len(self.text)

    def end_of_line(self):
        m = re.compile(r"[ \t\r]*(?:(?<=\s)#[^\n]*|#[^\n]*)?(?=\n|$)").match(self.text, self.i)
        if not m:
            raise Unreadable("text after a value")
        self.i = m.end()

    def dash(self):
        return self.text[self.i] == "-" and self.text[self.i + 1:self.i + 2] in ("", " ", "\n", "\r")

    def block(self, least):
        """The node that starts on a later line at column `least` or deeper; None when there is none."""
        if not self.skip() or self.column() < least:
            return None
        return self.node(self.column(), least - 1)

    def node(self, column, parent):
        """The node that starts here at `column`, inside a block at column `parent`."""
        if self.dash():
            return self.sequence(column)
        if _KEY.match(self.text, self.i):
            return self.mapping(column)
        return self.value(parent)

    def sequence(self, column):
        out = []
        while self.skip() and self.column() == column and self.dash():
            self.i += 1
            m = re.compile(r"[ ]*").match(self.text, self.i)
            self.i = m.end()
            if self.text[self.i:self.i + 1] in ("", "\n", "\r", "#"):
                out.append(self.block(column + 1))
            else:
                out.append(self.node(self.column(), column))
        return out

    def mapping(self, column):
        out = {}
        while self.skip() and self.column() == column and not self.dash():
            m = _KEY.match(self.text, self.i)
            if not m:
                raise Unreadable("a line that is not a key")
            key = m[1][1:-1] if m[1][0] in "'\"" else m[1]
            start = self.i + (m[1][0] in "'\"")
            if m[1][0] in "'\"" and m[1][0] in key:
                raise Unreadable(f"a key with a quote in it: {key[:30]}")
            if key in out or key == "<<" or "\\" in key:
                raise Unreadable(f"a key that cannot be trusted: {key[:30]}")
            name = Scalar(self.text, start, start + len(key))
            self.i = m.end()
            self.i = re.compile(r"[ \t]*").match(self.text, self.i).end()
            if self.text[self.i:self.i + 1] in ("", "\n", "\r", "#"):
                here = self.i
                if self.skip() and self.column() == column and self.dash():
                    value = self.sequence(column)
                else:
                    self.i = here
                    value = self.block(column + 1)
            else:
                value = self.value(column)
            out[key] = (name, value)
        if self.i < len(self.text) and self.column() > column:
            raise Unreadable("indentation that fits no block")
        return out

    def value(self, column):
        """A value that starts here; `column` is that of the key or dash it belongs to."""
        ch = self.text[self.i]
        if ch in "&*!%@`?,]}" or ch == "-" and self.text[self.i + 1:self.i + 2] in ("", " ", "\t", "\r", "\n"):
            raise Unreadable("an anchor, alias, tag or a value that cannot start this way")
        if ch in "|>":
            if not re.compile(r"[|>][0-9+-]*[ \t\r]*(?:(?<=\s)#[^\n]*)?(?=\n|$)").match(self.text, self.i):
                raise Unreadable("text after the start of a block")
            self.i = self.text.find("\n", self.i) % (len(self.text) + 1)
            body = re.compile(r"(?:\n(?:[ ]{%d,}[^\n]*|[ \t\r]*(?=\n|$)))*" % (column + 1)).match(self.text, self.i)
            self.i = body.end()
            self.no_more(column)
            return Scalar(self.text, body.start(), body.end())
        if ch in "[{":
            out = self.flow()
        elif ch in "'\"":
            out = self.quoted()
        else:
            m = re.compile(r"(?:[^\n#]|(?<!\s)#)*").match(self.text, self.i)
            out = Scalar(self.text, self.i, self.i + len(m[0].rstrip(" \t\r")))
            if re.search(r":(?=\s|$)", out.value):
                raise Unreadable("a plain value that holds a colon and a space")
            self.i = m.end()
        self.end_of_line()
        self.no_more(column)
        return out

    def no_more(self, column):
        here = self.i
        if self.skip() and self.column() > column:
            raise Unreadable("a value that goes on over lines")
        self.i = here

    def quoted(self):
        m = _QUOTED.match(self.text, self.i)
        if not m:
            raise Unreadable("a quote that does not close on its line")
        self.i = m.end()
        return Scalar(self.text, m.start() + 1, m.end() - 1)

    def flow(self):
        closer = {"[": "]", "{": "}"}[self.text[self.i]]
        out = [] if closer == "]" else {}
        self.i += 1
        while True:
            if not self.skip():
                raise Unreadable("a bracket that does not close")
            if self.text[self.i] == closer:
                self.i += 1
                return out
            item = self.flow_value()
            self.skip()
            value, pair = None, self.text[self.i:self.i + 1] == ":"
            if pair:
                if isinstance(item, Scalar) and self.text[item.end:item.end + 1] not in ("'", '"') \
                        and self.text[self.i + 1:self.i + 2] not in " \t\r\n,[]{}":
                    raise Unreadable("a colon that may be part of the value")
                self.i += 1
                self.skip()
                value = None if self.text[self.i:self.i + 1] in (",", closer) else self.flow_value()
                self.skip()
            if closer == "]" and not pair:
                out.append(item)
            elif not isinstance(item, Scalar) or "\\" in item.value or item.value == "<<" or closer == "}" and item.value in out:
                raise Unreadable("a key that cannot be trusted")
            elif closer == "]":
                out.append({item.value: (item, value)})  # `[key: value]` is a list with a map in it
            else:
                out[item.value] = (item, value)
            if self.text[self.i:self.i + 1] == ",":
                self.i += 1
            elif self.text[self.i:self.i + 1] != closer:
                raise Unreadable("a flow collection that cannot be read")

    def flow_value(self):
        ch = self.text[self.i:self.i + 1]
        if ch in ("[", "{"):
            return self.flow()
        if ch in ("'", '"'):
            return self.quoted()
        m = _FLOW_PLAIN.match(self.text, self.i)
        word = m[0].rstrip()
        if not word or word[0] in "&*!%@`|>?" or word == "-" or word.startswith("- "):
            raise Unreadable("a flow value that cannot be read")
        out = Scalar(self.text, self.i, self.i + len(word))
        self.i = m.end()
        return out


def load(text):
    """The document as dicts, lists and `Scalar`s. A map is {key: (Scalar of the key, value)}."""
    if re.search("\r(?!\n)|[\x85\u2028\u2029]", text):
        raise Unreadable("a line break other than LF or CRLF")
    reader = _Reader(text)
    try:
        if reader.skip() and reader.column() == 0 and re.compile(r"---(?=\s|$)").match(reader.text, reader.i):
            reader.i += 3
            reader.end_of_line()
        out = reader.block(0)
        if reader.skip():
            raise Unreadable("text the reader could not place")
    except (RecursionError, IndexError) as e:
        raise Unreadable(type(e).__name__) from None
    return out


def child(node, *keys):
    """The value under `keys`, or None where the path does not exist."""
    for key in keys:
        node = node[key][1] if isinstance(node, dict) and key in node else None
    return node


def word(node):
    """The text of a scalar, "" for everything else."""
    return node.value if isinstance(node, Scalar) else ""
