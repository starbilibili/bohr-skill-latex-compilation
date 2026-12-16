"""Preserve original bytes. Only explicit data channels can contribute tables."""

from common import *
import sqlite3, contextlib
from tool_runner import run


def role(f):
    x = f.suffix.lower()
    if f.name.lower() in ("case.json", "task.md"):
        return "control_meta"
    if x == ".tex":
        return "tex_source"
    if x in (".bib", ".bst", ".bbx", ".cbx"):
        return "bib_database"
    if x in (".cls", ".sty", ".clo", ".def"):
        return "template_class_or_style"
    if x in (".md", ".txt", ".docx", ".html", ".pdf"):
        return "source_prose_or_guide"
    if x in (".csv", ".tsv", ".xlsx", ".db", ".sqlite", ".json"):
        return "source_data_table"
    return "noise_asset"


def walk(root, exclude, limits):
    for d, dirs, files in os.walk(
        root, onerror=lambda e: limits.append("inaccessible:" + str(e.filename))
    ):
        dirs.sort()
        for n in sorted(dirs + files):
            f = Path(d) / n
            k = f.relative_to(root).as_posix()
            mode = f.lstat().st_mode
            if k in exclude or f.is_symlink() or not mode & 0o444 or n in dirs and not mode & 0o111:
                if n in dirs:
                    dirs.remove(n)
                if k not in exclude:
                    limits.append("inaccessible:" + k)
            elif n in files and f.is_file():
                try:
                    if f.stat().st_uid == os.geteuid() and not mode & 0o400:
                        raise PermissionError()
                    with f.open("rb") as stream:
                        stream.read(1)
                except OSError:
                    limits.append("unreadable:" + k)
                    continue
                yield k, f


def graph(src, main):
    from tex_structure_and_bib_auditor import mask, group

    edges = {}
    errors = []

    def visit(k, path):
        if k in path:
            errors.append("circular_input:" + " -> ".join(path + [k]))
            return
        if k in edges:
            return
        edges[k] = []
        if not safe(src, k).is_file():
            errors.append("missing_subfile:" + k)
            return
        if not k.endswith(".tex"):
            return
        body = mask(textfile(src / k))
        for test in re.finditer(r"\\IfFileExists\b", body):
            end = test.end()
            try:
                for _ in range(3):
                    _, end = group(body, end)
            except ValueError:
                continue
            body = body[: test.start()] + " " * (end - test.start()) + body[end:]
        for cmd, files in re.findall(
            r"\\(input|include|subfile|bibliography|addbibresource)\s*(?:\[[^]]*\])?\{([^}]+)\}",
            body,
        ):
            for name in files.split(","):
                ext = ".bib" if "bib" in cmd else ".tex"
                name = name.strip()
                if re.search(r"#\d", name):
                    continue
                if not name.endswith(ext):
                    name += ext
                choices = [os.path.normpath(Path(z).parent / name) for z in (main, k)]
                rel = next((x for x in choices if (src / x).is_file()), choices[0])
                edges[k].append(rel)
                visit(rel, path + [k])

    visit(main, [])
    return edges, errors


def probe_tex_toolchain(w, src, stdlib=False):
    names = "pdflatex xelatex lualatex latexmk bibtex biber chktex kpsewhich fc-list pdftotext pdftoppm".split()
    tools = {}
    packages = {}
    fonts = []
    for n in names:
        exe = None if stdlib else shutil.which(n)
        if exe:
            rec, out = run(w, [exe, "--version"], w, 5, tool="probe")
            tools[n] = dict(
                path=exe, version=out.strip().split("\n")[0][:200], returncode=rec["returncode"]
            )
    body = "\n".join(textfile(src / k) for k in tree(src) if k.endswith((".tex", ".cls", ".sty")))
    if "kpsewhich" in tools:
        want = {
            n.strip()
            + "."
            + ("cls" if cmd == "documentclass" else "bst" if cmd == "bibliographystyle" else "sty")
            for cmd, s in re.findall(
                r"\\(documentclass|usepackage|RequirePackage|bibliographystyle)\s*(?:\[[^]]*\])?\s*\{([^}]+)\}",
                body,
            )
            for n in s.split(",")
            if re.fullmatch(r"[\w.-]+", n.strip())
        }
        if want:
            _, out = run(w, ["kpsewhich", *sorted(want)], w, 5, tool="probe")
            found = {Path(x).name: x for x in out.splitlines() if x}
            packages = {k: (k if (src / k).exists() else found.get(k)) for k in sorted(want)}
    if "fc-list" in tools and re.search(r"fontspec|ctex|CJK|setmainfont", body):
        _, out = run(w, ["fc-list", ":", "family", "fontversion"], w, 5, tool="probe")
        fonts = sorted(set(out.splitlines()))
    return dict(
        toolchain_available=bool(set(tools) & set(RULES["engines"])),
        tools=tools,
        missing=[n for n in names if n not in tools],
        packages=packages,
        fonts=fonts,
        stdlib_only=stdlib,
    )


def json_tables(x, key="data"):
    if isinstance(x, list) and x:
        if all(isinstance(v, dict) for v in x):
            names = unique(k for r in x for k in r if k not in POL["skip"])
            if names:
                yield key, [names] + [[r.get(k) for k in names] for r in x]
        elif all(isinstance(v, list) for v in x):
            yield key, x
    elif isinstance(x, dict):
        for k, v in x.items():
            if k not in POL["skip"]:
                yield from json_tables(v, k)


def tables(f):
    x = f.suffix.lower()
    if x == ".xlsx":
        yield from xlsx(f)
    elif x in (".db", ".sqlite"):
        with contextlib.closing(sqlite3.connect(f.as_uri() + "?mode=ro&immutable=1", uri=True)) as db:
            for (name,) in db.execute("select name from sqlite_master where type='table' order by name"):
                c = db.execute('SELECT * FROM "' + name.replace('"', '""') + '"')
                yield name, [[s[0] for s in c.description]] + list(c)
    elif x == ".json":
        yield from json_tables(json.loads(textfile(f)))
    else:
        yield "data", list(csv.reader(io.StringIO(textfile(f)), delimiter="\t" if x == ".tsv" else ","))


def inventory(a):
    w, src = paths(a)
    root = a.input
    o = a.output
    case = a.case or root / "case.json"
    task = a.task or root / "task.md"
    if not all(p.is_relative_to(root) for p in (case, task)):
        raise ValueError("control outside input")
    cid = obj(load(case)).get("case_id")
    write(
        o / "result.json",
        dict(
            case_id=cid,
            status="partial",
            uncertainty=["inventory in progress"],
            sources=[],
            change_records=[],
        ),
    )
    limits = []
    notes = []
    files = []
    rows = []
    data = []
    mains = []
    subfiles = []
    names = set()
    raw = w / "snapshots/raw"
    if not root.is_dir():
        raise ValueError("missing input")
    for d in (src, raw):
        if d.resolve() != d:
            raise ValueError("unsafe directory")
        if d.exists():
            shutil.rmtree(d)
        ensure_dir(d)
    write(w / "tool_trace.jsonl", "")

    def add_table(k, i, label, rs, emit=True):
        if len(rs) < 2:
            return
        cells = [
            dict(row=j, column=c, value=str(v), missing=missing(v))
            for j, r in enumerate(rs, 1)
            for c, v in enumerate(r, 1)
        ]
        nums = [Decimal(v["value"]) for v in cells if re.fullmatch(r"[-+]?\d+(?:\.\d+)?", v["value"])]
        data.append(
            dict(
                file=k,
                page=i,
                label=label,
                cells=cells,
                numeric_count=len(nums),
                minimum=str(min(nums)) if nums else None,
                maximum=str(max(nums)) if nums else None,
            )
        )
        if emit:
            for j, r in enumerate(rs, 1):
                rows.append(
                    dict(
                        file=k,
                        page=i,
                        line=j,
                        anchor=f"{k}:p{i}:l{j}",
                        text=" | ".join(str(v) for v in r),
                        reference=False,
                        code=False,
                    )
                )

    assets = list(walk(root, [x for x in a.exclude if x != "."], limits))
    texbody = ""
    for k, f in assets:
        if f.suffix.lower() == ".tex":
            try:
                texbody += textfile(f) + "\n"
            except OSError:
                pass
    for k, f in assets:
        try:
            b = f.read_bytes()
        except OSError:
            limits.append("unreadable:" + k)
            continue
        target = safe(raw, k)
        write(target, b)
        target.chmod(0o444)
        r = role(f)
        x = f.suffix.lower()
        if f.name in names:
            notes.append("duplicate_basename:" + k)
        names.add(f.name)
        item = dict(
            relpath=k,
            role=r,
            asset_id=k + "@" + digest(k.encode())[:8],
            size_bytes=len(b),
            sha256=digest(b),
            mode=f.stat().st_mode & 0o7777,
        )
        files.append(item)
        if r == "control_meta":
            continue
        if (
            x in SOURCE
            and x != ".pdf"
            and (
                x not in (".csv", ".png", ".jpg", ".jpeg", ".eps", ".dat")
                or f.name in texbody
                or f.stem + "}" in texbody
            )
        ):
            write(safe(src, k), b)
        if r == "noise_asset":
            notes.append("noise_asset:" + k)
            continue
        try:
            if x not in (".pdf", ".xlsx", ".sqlite", ".db", ".docx"):
                s, enc, issues = decode_text(b)
                notes.extend(k + ":" + v for v in issues)
                item["encoding"] = enc
            if r == "source_data_table":
                n = len(data)
                for i, (label, rs) in enumerate(tables(target), 1):
                    add_table(k, i, label, rs)
                if n == len(data) and x != ".json":
                    limits.append("empty_table:" + k)
                elif x == ".json" and n == len(data):
                    rows.extend(chunks(k, s))
                continue
            if x == ".pdf":
                pdf = extract_pdf(target, a.stdlib_only)
                item["extractor"] = pdf["extractor"]
                notes.extend(k + ":" + v for v in pdf["issues"])
                if pdf["status"] != "ok":
                    limits.append(pdf["status"] + ":" + k)
                ref = False
                for i, ls in pdf["pages"]:
                    for row in chunks(k, "\n".join(ls), i):
                        if (
                            ref
                            and BODY_HEADING.match(row["text"])
                            and leaves_references(row["text"], row["text"])
                        ):
                            ref = False
                        ref = ref or row["reference"]
                        row["reference"] = ref
                        rows.append(row)
                continue
            if x == ".docx":
                with zipfile.ZipFile(target) as z:
                    s = "\n".join(
                        "".join(p.itertext())
                        for p in ET.fromstring(z.read("word/document.xml")).iterfind(".//{*}p")
                    )
            if x == ".html":
                s = re.sub("<[^>]+>", " ", s)
            if x == ".tex" and re.search(r"(?m)^[ \t]*\\documentclass", s):
                if re.search(r"\\documentclass\s*(?:\[[^]]*\]\s*)?\{\s*subfiles\s*\}", s):
                    subfiles.append(k)
                else:
                    mains.append(k)
            block = list(chunks(k, s))
            rows.extend(block)
            if x == ".md":
                runrows = []
                for row in block + [{}]:
                    line = row.get("text") or ""
                    if "|" in line and not row["code"] and not row["reference"]:
                        runrows.append([v.strip() for v in line.strip().strip("|").split("|")])
                    else:
                        if len(runrows) >= 3 and all(re.fullmatch(":?-+:?", v) for v in runrows[1]):
                            add_table(k, 1, "markdown", [runrows[0], *runrows[2:]], False)
                        runrows = []
        except Exception as e:
            limits.append("decode:" + k + ":" + str(e)[:120])
    if not data:
        for key in ("measurements", "data_rows", "experimental_data", "data"):
            for i, (label, rs) in enumerate(json_tables(obj(load(case)).get(key), key), 1):
                add_table(case.name, len(data) + 1, label, rs)
    tex = sorted(k for k in tree(src) if k.endswith(".tex"))
    mode = "repair_and_migrate" if tex else "from_source_draft"
    if not tex:
        write(src / "main.tex", "\\documentclass{article}\n\\begin{document}\n\\end{document}\n")
        if not (src / "refs.bib").exists():
            write(src / "refs.bib", "")
    mains = sorted(mains) + sorted(subfiles)
    main = next(iter(mains or tex), "main.tex")
    edges, errors = graph(src, main)
    if tex:
        from tex_structure_and_bib_auditor import stage_figures

        stage_figures(w, src, main)
    inv = dict(
        input=str(root),
        case_id=cid,
        case_sha256=hashfile(case),
        task_sha256=hashfile(task) if task.exists() else None,
        case_file=str(case),
        task_file=str(task),
        exclude=a.exclude,
        files=files,
        tables=data,
        authoring_mode=mode,
        main_tex=main,
        mains=mains,
        dependencies=edges,
        issues=errors,
        limits=limits,
        advisory_issues=notes,
        toolchain=probe_tex_toolchain(w, src, a.stdlib_only),
    )
    write(w / "snapshot_manifest.json", dict(files=files))
    write(w / "source_chunks.jsonl", lines(rows))
    inv["chunks_sha256"] = hashfile(w / "source_chunks.jsonl")
    write(w / "tex_inventory.json", inv)
    summary = [
        mode,
        main,
        str(errors),
        str(limits),
        str(notes),
        "tables " + str(len(data)),
        "tools " + str(list(inv["toolchain"]["tools"])),
    ] + [v["role"] + " " + v["relpath"] for v in files]
    write(w / "inventory_digest.md", "\n".join(summary).encode()[:1800].decode("utf8", "ignore"))
    trace(w, "tex_inventory", sha256=hashfile(w / "tex_inventory.json"))
    print(mode, main[:150], len(files), "assets", len(limits), "limits")


def main():
    p = parser()
    p.add_argument("--exclude", nargs="*", default=[])
    inventory(p.parse_args())


if __name__ == "__main__":
    cli(main)
