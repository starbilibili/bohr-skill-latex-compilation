"""Position preserving lexer, group parser and project-wide static rules."""

from common import *
from tex_project_inventory import graph

SKIP = re.compile(
    r"\\begin\{(verbatim\*?|lstlisting|minted)\}.*?\\end\{\1\}|\\verb\*?([^\w\s]).*?\2|\\(?:url|href|path)\b(?=\s*\{)|\\[\\%{}$&#_]|%[^\n]*",
    re.S,
)


def mask(s, swallowed=None):
    def sub(m):
        if (
            m[0].startswith("%")
            and m.start()
            and s[m.start() - 1].isdigit()
            and re.search(r"\S", m[0][1:])
            and swallowed is not None
        ):
            swallowed.append(m.start())
        if m[0] == "\\\\":
            return m[0]
        return re.sub("[^\n]", " ", m[0])

    parts = []
    pos = 0
    while m := SKIP.search(s, pos):
        parts.append(s[pos : m.start()])
        pos = m.end()
        if m[0] in (r"\url", r"\href", r"\path"):
            try:
                _, end = group(s, pos)
                if m[0] == r"\href":
                    _, end = group(s, end)
                parts.append(re.sub("[^\n]", " ", s[m.start() : end]))
                pos = end
                continue
            except ValueError:
                pass  # Leave malformed arguments visible to the brace checker.
        parts.append(sub(m))
    return "".join(parts) + s[pos:]


def group(s, pos):
    while pos < len(s) and s[pos].isspace():
        pos += 1
    if pos >= len(s) or s[pos] not in '{"(':
        raise ValueError("expected grouped argument")
    left = s[pos]
    right = {"{": "}", "(": ")", '"': '"'}[left]
    depth = 0
    braces = 0
    quote = False
    for m in re.finditer(r'\\.|[{}()"]', s[pos + 1 :]):
        t = m[0]
        if left == "(" and t == '"' and not braces:
            quote = not quote
        if left != "{" and t in "{}":
            braces += 1 if t == "{" else -1
        if braces or quote:
            continue
        if t == right:
            if not depth:
                return s[pos + 1 : pos + 1 + m.start()], pos + 1 + m.end()
            depth -= 1
        elif t == left:
            depth += 1
    raise ValueError("unclosed group")


def bib_entries(s):
    i = 0
    while m := re.search(r"@(\w+)\s*(?=[{(])", s[i:]):
        start = i + m.start()
        body, i = group(s, i + m.end())
        kind = m[1].lower()
        if kind in ("comment", "string", "preamble"):
            continue
        key, _, rest = body.partition(",")
        fields = {}
        p = 0
        while p < len(rest):
            f = re.match(r"[\s,]*([A-Za-z0-9_:-]+)\s*=\s*", rest[p:])
            if not f:
                if rest[p:].strip(" ,\t\r\n"):
                    raise ValueError("malformed field " + key)
                break
            p += f.end()
            if rest[p : p + 1] in ("{", '"'):
                v, p = group(rest, p)
            else:
                v = rest[p:].split(",", 1)[0]
                p += len(v)
            if f[1].lower() in fields:
                raise ValueError("duplicate field " + key)
            fields[f[1].lower()] = v.strip()
        yield key.strip(), kind, fields, s.count("\n", 0, start) + 1


def split_cells(s, sep):
    depth = 0
    start = 0
    for m in re.finditer(r"\\\\(?:\[[^]]*\])?|\\(?:begin|end)\{[^}]+\}|[{}&]", s):
        t = m[0]
        if t == "{" or t.startswith("\\begin"):
            depth += 1
        elif t == "}" or t.startswith("\\end"):
            depth -= 1
        elif not depth and t.startswith(sep):
            yield start, s[start : m.start()]
            start = m.end()
    yield start, s[start:]


def colcount(spec):
    i = n = 0
    while i < len(spec):
        c = spec[i]
        i += 1
        if c in "@!><":
            _, i = group(spec, i)
        elif c == "*":
            num, i = group(spec, i)
            expr, i = group(spec, i)
            n += int(num) * colcount(expr)
        elif c in "pmb":
            _, i = group(spec, i)
            n += 1
        elif c == "[":
            i = spec.index("]", i) + 1
        elif c.isalpha():
            n += 1
        elif c == "{":
            _, i = group(spec, i - 1)
    return n


TABLE = re.compile(r"\\begin\{(tabular[x*y]?|longtable|array)\}\s*(?:\[[^]]*\])?(.*?)\\end\{\1\}", re.S)


def column_spec(m):
    body = m[2]
    i = 0
    if m[1] in ("tabularx", "tabular*", "tabulary"):
        _, i = group(body, i)
    align = re.match(r"\s*\[[tbclr]\]", body[i:])
    if align:
        i += align.end()
    return group(body, i)


def tabrows(m):
    body = m[2]
    spec, i = column_spec(m)
    count = colcount(spec)
    for off, r in split_cells(body[i:], "\\\\"):
        row = re.sub(
            r"\\(?:hline|toprule|midrule|bottomrule|endhead|endfirsthead|endfoot|endlastfoot|addlinespace)\b(?:\[[^]]*\])?|\\c?m?id?line(?:\([^)]*\))?\{[^}]*\}|\\(?:cmidrule|cline)(?:\([^)]*\))?\{[^}]*\}",
            "",
            r,
        )
        if not row.strip() or row.strip().startswith("\\caption"):
            continue
        cells = [v.strip() for _, v in split_cells(row, "&")]
        actual = len(cells) + sum(int(v) - 1 for v in re.findall(r"\\multicolumn\s*\{(\d+)\}", row))
        yield m.start(2) + i + off + max(
            0, r.find(row.strip().splitlines()[0])
        ), spec, count, actual, cells


MATH = set(
    "equation align alignat gather multline displaymath math eqnarray flalign split aligned cases array matrix pmatrix bmatrix vmatrix Vmatrix Bmatrix smallmatrix gathered".split()
)
TOK = re.compile(r"\\(begin|end)\s*\{([^}]+)\}|\\\\|\\[()[\]]|\$\$?|[{}&#_^]|\\[a-zA-Z@]+")


def inspect_structure(s, issue, plan):
    env = []
    math = []
    brace = []
    for m in TOK.finditer(s):
        t = m[0]
        pos = m.start()
        e = (m[2] or "").rstrip("*")
        if m[1] == "begin":
            env.append((m[2], pos))
            if m[2] in RULES["forbid_env"]:
                issue("deprecated_eqnarray", pos)
            if e in MATH:
                math.append((m[2], pos))
        elif m[1] == "end":
            if not env or env[-1][0] != m[2]:
                issue("environment_mismatch", pos, m[2])
            else:
                env.pop()
            if e in MATH:
                if not math or math[-1][0] != m[2]:
                    issue("math_delimiter_mismatch", pos)
                else:
                    math.pop()
        elif t == "{":
            brace.append(pos)
        elif t == "}":
            if not brace:
                issue("brace_mismatch", pos)
            else:
                brace.pop()
        elif t in ("$", "$$", "\\(", "\\["):
            if math and t == math[-1][0]:
                math.pop()
            else:
                math.append((t, pos))
        elif t in ("\\)", "\\]"):
            if math and math[-1][0] == {"\\)": "\\(", "\\]": "\\["}[t]:
                math.pop()
            else:
                issue("math_delimiter_mismatch", pos)
        elif t == "&" and not any(
            x.rstrip("*") in MATH | {"tabular", "tabularx", "tabulary", "longtable", "alignedat"}
            for x, _ in env
        ):
            issue("bare_ampersand", pos)
        elif not math and t in (
            "_",
            "#",
            "^",
            "\\alpha",
            "\\beta",
            "\\gamma",
            "\\frac",
            "\\sum",
            "\\int",
            "\\sqrt",
            "\\times",
            "\\leq",
        ):
            if (
                t == "#"
                and re.match("[1-9]", s[m.end() :])
                or re.search(
                    r"\\(?:input|include|includegraphics|bibliography|addbibresource|label|[a-zA-Z]*ref|[a-zA-Z]*cite[a-z]*)\*?(?:\[[^]]*\])*\{[^}]*$",
                    s[max(0, pos - 250) : pos],
                )
            ):
                continue
            issue({"_": "bare_underscore", "#": "bare_hash"}.get(t) or "math_macro_outside_math", pos, t)
    for e, i in env:
        issue("unclosed_environment", i, e)
    for e, i in math:
        issue("math_delimiter_mismatch", i, e)
    for i in brace:
        issue("brace_mismatch", i)
    for m in re.finditer(
        r"\$([^$]+)\$|\\\[(.*?)\\\]|\\begin\{(?:equation|align|gather)\*?\}(.*?)\\end", s, re.S
    ):
        if re.search(RULES["unit"] + r"|(?<![\\\w])(?:sin|log|cos|tan)\s*\(", m[0]):
            issue("italic_unit_or_operator", m.start(), m[0][:80], True)
    for m in re.finditer(r"\\begin\{(figure|table)\*?\}(.*?)\\end\{\1\*?\}", s, re.S):
        body = m[2]
        label = re.search(r"\\label\s*\{", body)
        cap = body.find("\\caption")
        if label and (cap < 0 or label.start() < cap):
            issue("label_before_caption", m.start(2) + label.start())
        if (
            plan.get("template_cls") in ("IEEEtran", "acmart")
            and "\\textwidth" in body
            and m[0].startswith("\\begin{table}")
        ):
            issue("consider_table_star", m.start(), "", True)
    for m in re.finditer(r"\\(?:scalebox|resizebox)\*?\s*", s):
        try:
            _, p = group(s, m.end())
            if "resizebox" in m[0]:
                _, p = group(s, p)
            body, _ = group(s, p)
            if TABLE.search(body) and not string(plan.get("scaling_waiver")):
                issue("forbidden_table_scaling_mask", m.start())
        except ValueError:
            issue("malformed_scale", m.start())
    for m in TABLE.finditer(s):
        try:
            for pos, spec, n, c, cells in tabrows(m):
                if n != c:
                    issue("tabular_column_mismatch", pos, f"{n} declared, {c} used")
            if m[1] != "array" and (
                re.search(r"\\hline\s*\\hline", m[0])
                or "|" in column_spec(m)[0]
                or not all("\\" + k in m[0] for k in RULES["booktabs"])
            ):
                issue("booktabs_rules", m.start(), "", not plan.get("require_booktabs"))
        except (ValueError, IndexError):
            issue("invalid_column_spec", m.start())


CITE = r"(?:[cC]ite(?:[pt]|al[pt]|num|author|year(?:par)?|title|url|date|field|fullauthor|alp|text|s|alt|authorfull)?|(?:[Nn]o|[Aa]uto|[Pp]aren|[Tt]ext|[Ff]oot(?:full)?|[Ff]ull|[Ss]uper|[Ss]mart|[Oo]p|[Ii]nline|[Vv]|[Aa]uthor|[Yy]ear)[Cc]ites?)"


def project_packages(src, edges):
    local = {Path(f).name: f for f in tree(src) if f.endswith((".cls", ".sty"))}
    visited = set()
    packages = []

    def collect(k):
        if k in visited or not (src / k).is_file():
            return
        visited.add(k)
        s = mask(textfile(src / k))
        for m in re.finditer(
            r"\\(usepackage|RequirePackage|documentclass|LoadClass)\s*(?:\[([^]]*)\])?\s*\{([^}]+)\}", s
        ):
            cls = m[1] in ("documentclass", "LoadClass")
            for name in map(str.strip, m[3].split(",")):
                if not cls:
                    packages.append(
                        dict(
                            name=name,
                            options=sorted({v.strip() for v in (m[2] or "").split(",") if v.strip()}),
                            file=k,
                            line=s.count("\n", 0, m.start()) + 1,
                        )
                    )
                target = local.get(name + (".cls" if cls else ".sty"))
                if target:
                    collect(target)

    for k in edges:
        if k.endswith(".tex"):
            collect(k)
    return packages


def pdf_figures(src, main, raw=None):
    for k in tree(src):
        if not k.endswith(".tex"):
            continue
        for name in re.findall(
            r"\\includegraphics\*?\s*(?:\[[^]]*\]\s*)?\{([^{}]+)\}", mask(textfile(src / k))
        ):
            nm = name.strip()
            if not nm or "#" in nm:
                continue
            cand = os.path.normpath(Path(main).parent / nm)
            if nm.lower().endswith(".pdf"):
                yield cand
            elif not Path(nm).suffix:
                cand_pdf = cand + ".pdf"
                if (src / cand_pdf).is_file() or (raw is not None and (raw / cand_pdf).is_file()):
                    yield cand_pdf


def stage_figures(w, src, main):
    raw = w / "snapshots/raw"
    for k in pdf_figures(src, main, raw=raw):
        try:
            source, dest = safe(raw, k), safe(src, k)
        except ValueError:
            continue
        if source.is_file() and not dest.exists():
            write(dest, source.read_bytes())


def audit(w, plan):
    src = w / "edited_src"
    main = string(plan.get("main_tex"))
    issues = []
    labels = {}
    bib = {}
    refs = []
    cites = []
    texts = {}
    lookup = evidence(w)

    def add(category, file=main, line=1, detail="", warning=False):
        issues.append(
            dict(
                category=category,
                file=file,
                line=line,
                detail=detail,
                severity="advisory" if warning else "blocking",
            )
        )

    for e in validate_against_contract(plan, schema("edit_and_build_plan")):
        add("plan_schema", detail=e)
    for e in placeholder_scan(plan):
        add("placeholder_text", detail=e)
    if (w / "draft.md").is_file():
        for e in placeholder_scan(textfile(w / "draft.md")):
            add("placeholder_text", detail="draft.md " + e)
    if not main.endswith(".tex") or not safe(src, main).is_file():
        add("missing_main")
        edges = {}
    else:
        edges, errors = graph(src, main)
        for e in errors:
            add(e.split(":")[0], detail=e)
    for k in arr(plan.get("subfiles")) + arr(plan.get("bib_files")):
        if not string(k) or not safe(src, k).is_file():
            add("missing_planned_file", detail=str(k))
    for b in arr(plan.get("source_fact_bindings")):
        if not anchored(lookup, obj(b).get("source_anchor"), obj(b).get("quote")):
            add("invalid_source_binding")
    cls = string(plan.get("template_cls")).removesuffix(".cls")
    tpl = obj(RULES["templates"].get(cls))
    for k in tree(src):
        if k.endswith(".bib"):
            try:
                for key, kind, fields, line in bib_entries(textfile(src / k)):
                    if key in bib:
                        add("duplicate_bib_key", k, line, key)
                    bib[key] = dict(kind=kind, fields=fields, file=k, line=line)
                    for field in (RULES["fields"].get(kind) or "title").split():
                        if not any(fields.get(v) for v in field.split("|")):
                            add("missing_bib_field", k, line, key + ":" + field, True)
                    title = fields.get("title") or ""
                    for word in RULES["protect"]:
                        if re.search(r"\b" + word + r"\b", re.sub(r"\{[^{}]*\}", "", title)):
                            add("unprotected_bib_title", k, line, key + ":" + word, True)
            except ValueError as ex:
                add("malformed_bib", k, 1, str(ex))
    figures = set(pdf_figures(src, main)) if main else set()
    for k in sorted(figures | {k for k in tree(src) if k.lower().endswith(".pdf")}):
        try:
            f, original = safe(src, k), safe(w / "snapshots/raw", k)
        except ValueError:
            add("unsafe_input_path", detail="figure:" + str(k))
            continue
        if (
            k not in figures
            or not f.is_file()
            or not original.is_file()
            or k == str(Path(main).with_suffix(".pdf"))
            or hashfile(f) != hashfile(original)
            or not f.read_bytes().startswith(b"%PDF-")
            or not f.read_bytes().rstrip().endswith(b"%%EOF")
        ):
            add("invalid_pdf_figure", detail=k)
    packages = project_packages(src, edges)
    for k in edges:
        if not k.endswith(".tex") or not (src / k).is_file():
            continue
        swallowed = []
        s = mask(textfile(src / k), swallowed)
        texts[k] = s

        def issue(cat, pos, detail="", warning=False):
            add(cat, k, s.count("\n", 0, pos) + 1, detail, warning)

        for pos in swallowed:
            issue("suspicious_percent_comment_swallow", pos)
        inspect_structure(s, issue, plan)
        for m in re.finditer(
            r"\\(label|bibitem|(?:auto|page|eq|c|C|v)?ref|"
            + CITE
            + r")\*?\s*(?:\[[^]]*\]\s*)*\{([^}]+)\}",
            s,
        ):
            for key in map(str.strip, m[2].split(",")):
                loc = (key, k, s.count("\n", 0, m.start()) + 1)
                if m[1] == "label":
                    if key in labels:
                        issue("duplicate_label", m.start(), key)
                    labels[key] = loc[1:]
                elif m[1] == "bibitem":
                    bib[key] = dict(file=k, line=loc[2], kind="inline", fields={})
                elif "cite" in m[1].lower():
                    if key != "*":
                        cites.append(loc)
                else:
                    refs.append(loc)
    for seq, index, category in [(refs, labels, "undefined_ref"), (cites, bib, "undefined_citation")]:
        for key, k, line in seq:
            if key not in index:
                add(category, k, line, key)
            elif seq is cites and bib[key]["kind"] != "inline" and bib[key]["file"] not in edges:
                add("unlinked_bib", k, line, key)
    seen = {}
    engine = plan.get("target_engine")
    for p in packages:
        n = p["name"]

        def problem(cat, warning=False):
            add(cat, p["file"], p["line"], n, warning)

        if n in seen:
            if not set(p["options"]).issubset(seen[n]):
                problem("package_option_clash")
            continue
        if n == "hyperref" and "cleveref" in seen:
            problem("cleveref_before_hyperref")
        if "hyperref" in seen and n in RULES["late_after"]:
            problem("hyperref_too_early")
        if n == "fontspec" and engine == "pdflatex":
            problem("engine_package_mismatch")
        for x, y in RULES["conflicts"]:
            if n == x and y in seen or n == y and x in seen:
                problem(
                    "natbib_vs_biblatex_conflict"
                    if y == "biblatex"
                    else "engine_package_mismatch" if x == "fontspec" else "subfigure_conflict"
                )
        if n in arr(tpl.get("forbidden")):
            problem("template_disallowed_package")
        if n == "minted":
            problem("shell_escape_risk", True)
        seen[n] = p["options"]
    full = "\n".join(texts.values())
    if not re.search(r"\\documentclass\s*(?:\[[^]]*\])?\s*\{" + re.escape(cls) + r"\}", full):
        add("template_class_mismatch")
    if "\\begin{document}" not in full:
        add("missing_document")
    declarations = re.sub(r"\\(?:newcommand|renewcommand|providecommand)\*?\s*\{\\\w+\}", "", full)
    for field in aslist(tpl.get("required")) + arr(plan.get("template_required_fields")):
        n = string(field).lstrip("\\")
        if not n or not re.search(
            r"\\(?:begin\{" + re.escape(n) + r"\}|" + re.escape(n) + r"\b)(?!\})", declarations
        ):
            add("missing_template_field", detail=n)
    for k, s in texts.items():
        for m in re.finditer(r"\\begin\{(theorem|lemma|proposition|corollary)\}", s):
            defs = (
                full
                + "\n"
                + "\n".join(mask(textfile(src / v)) for v in tree(src) if v.endswith((".cls", ".sty")))
            )
            if not re.search(r"\\new(?:theorem|environment)\*?\{" + m[1] + r"\}", defs):
                add(
                    "undeclared_theorem",
                    k,
                    s.count("\n", 0, m.start()) + 1,
                    m[1],
                    cls not in ("article", "ctexart"),
                )
    if cites and plan.get("bib_backend") == "none" and any(v["kind"] != "inline" for v in bib.values()):
        add("missing_bib_backend")
    return json.loads(
        dump(
            dict(
                dependencies=edges,
                packages=packages,
                labels=labels,
                refs=refs,
                citations=cites,
                bib=bib,
                table_count=len(TABLE.findall(full)),
                issues=issues,
                blocking_issues=[v for v in issues if v["severity"] == "blocking"],
            )
        )
    )


def main():
    p = parser()
    p.add_argument("--apply-safe-fixes", action="store_true")
    a = p.parse_args()
    w, src = paths(a)
    file = w / "edit_and_build_plan.json"
    errors = []
    try:
        plan = obj(load(a.plan or file))
        if a.plan and a.plan != file:
            write(file, plan)
    except Exception as e:
        plan = {}
        errors.append("plan_unreadable:" + type(e).__name__ + " " + str(e)[:160])
    (w / "tex_plan_lock.json").unlink(missing_ok=True)
    try:
        if a.apply_safe_fixes and "escape_percent" in arr(plan.get("safe_fixes")):
            hist = w / "_audit/safe_fixes.json"
            events = readlines(hist) if hist.exists() else []
            for k in tree(src):
                if not k.endswith(".tex"):
                    continue
                s = textfile(src / k)
                pos = []
                mask(s, pos)
                new_events = []
                for i in reversed(pos):
                    new_events.append(dict(file=k, line=s.count("\n", 0, i) + 1, action="escape_percent"))
                    s = s[:i] + "\\" + s[i:]
                if pos:
                    write(src / k, s)
                    events.extend(reversed(new_events))
            write(hist, events)
        stage_figures(w, src, string(plan.get("main_tex")))
    except Exception as e:
        errors.append("prefix_stage:" + type(e).__name__ + " " + str(e)[:160])
    try:
        report = audit(w, plan)
    except Exception as e:
        report = dict(
            dependencies={},
            packages=[],
            labels={},
            refs=[],
            citations=[],
            bib={},
            table_count=0,
            issues=[],
        )
        errors.append("audit_failed:" + type(e).__name__ + " " + str(e)[:160])
    for e in errors:
        report["issues"].append(
            dict(
                category="stage_error",
                file=string(plan.get("main_tex")),
                line=0,
                detail=e,
                severity="blocking",
            )
        )
    report["blocking_issues"] = [v for v in report["issues"] if v["severity"] == "blocking"]
    write(w / "static_audit_report.json", report)
    trace(w, "tex_static_audit", sha256=hashfile(w / "static_audit_report.json"))
    print("blocking", len(report["blocking_issues"]), str(report["blocking_issues"])[:400])
    if report["blocking_issues"]:
        return 2
    write(w / "frozen_edit_plan.json", plan)
    write(w / "tex_plan_lock.json", locks(w))


if __name__ == "__main__":
    cli(main)
