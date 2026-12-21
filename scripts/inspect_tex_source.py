from common import *


def main():
    p = parser()
    for k in ("tree", "bib", "labels", "cites", "macros", "toolchain", "sources", "log", "regex"):
        p.add_argument("--" + k, action="store_true")
    for k in ("file", "lines", "search"):
        p.add_argument("--" + k)
    for k, v in [("limit", 20), ("offset", 0), ("max-chars", 3500), ("char-offset", 0)]:
        p.add_argument("--" + k, type=int, default=v)
    a = p.parse_args()
    w, src = paths(a)

    def candidates():
        if a.tree:
            yield from tree(src)
            return
        if a.toolchain:
            yield from dump(load(w / "tex_inventory.json")["toolchain"]).splitlines()
            return
        if a.sources:
            for row in readlines(w / ("source_chunks.json" if (w / "source_chunks.json").is_file() else "source_chunks.jsonl")):
                yield row["anchor"] + " " + row["text"]
            return
        root = w / "tex_build" if a.log else src
        for k in [a.file] if a.file else tree(root):
            if not a.file and not k.endswith(
                (".log", ".blg") if a.log else (".bib",) if a.bib else (".tex", ".sty", ".cls")
            ):
                continue
            start, end = ((a.lines or ":") + ":").split(":")[:2]
            for i, s in enumerate(textfile(safe(root, k)).splitlines(), 1):
                if i < int(start or 1) or i > int(end or 10**9):
                    continue
                if (
                    a.labels
                    and "\\label" not in s
                    or a.cites
                    and "cite" not in s
                    or a.macros
                    and not re.search(r"\\(?:def|newcommand|renewcommand|Declare)", s)
                ):
                    continue
                yield f"{k}:{i} {s}"

    import itertools

    filt = re.compile(a.search if a.regex else re.escape(a.search or ""), re.I)
    off = max(0, a.offset)
    output = "\n".join(
        itertools.islice(
            (re.sub(r"[\r\n\v\f\u2028\u2029]", " ", s) for s in candidates() if filt.search(s)),
            off,
            off + max(0, min(a.limit, 50)),
        )
    )
    start = max(0, a.char_offset)
    budget = max(0, min(3500, a.max_chars))
    output = output[start:]
    if len(output) > budget:
        keep = budget
        for _ in range(3):
            marker = f"\n...[truncated] next: --char-offset {start + keep}"
            keep = max(0, budget - len(marker))
        output = output[:keep] + marker
    trace(w, "tex_source_inspect", sha256=digest(output.encode()))
    sys.stdout.write(output)


if __name__ == "__main__":
    cli(main)
