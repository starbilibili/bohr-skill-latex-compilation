"""Reconcile against the immutable input index, including location-specific edits."""

from common import *
from tex_structure_and_bib_auditor import mask, bib_entries, TABLE, tabrows, split_cells
import difflib, decimal

CATEGORIES = "structure_and_packages math_and_tables citations_and_refs compilation_and_repro source_provenance limitations_and_human_checks".split()
FACT = "audit_id,item_type,target_in_tex,tex_location,source_asset_id,source_anchor,source_value_or_quote,tex_value_or_citation,reconciliation_status,requires_human_confirmation,notes".split(
    ","
)
NUM = r"(?<![\d.])[-+]?(?:\d+(?:\.\d+)?|\.\d+)(?:[eE][+-]?\d+)?(?!\d)"


def numbers(s):
    return [Decimal(m) for m in re.findall(NUM, s)]


def diff(w):
    src = w / "edited_src"
    raw = w / "snapshots/raw"
    result = []
    edited = set(tree(src))
    for k in sorted(edited | {v["relpath"] for v in manifest(w)}):
        if (
            Path(k).suffix.lower()
            not in SOURCE - {".png", ".jpg", ".jpeg", ".eps", ".pdf", ".dat", ".csv"}
            and k not in edited
        ):
            continue
        if Path(k).suffix.lower() in (".png", ".jpg", ".jpeg", ".eps", ".pdf"):
            continue
        a, b = raw / k, src / k
        for line in difflib.unified_diff(
            textfile(a).splitlines(True) if a.exists() else [],
            textfile(b).splitlines(True) if b.exists() else [],
            "a/" + k if a.exists() else "/dev/null",
            "b/" + k if b.exists() else "/dev/null",
        ):
            result.append(line if line.endswith("\n") else line + "\n\\ No newline at end of file\n")
    return "".join(result)


def verify_numbers(value, build=None, static=None, allowed=()):
    build = obj(build)
    static = obj(static)
    bad = []
    measured = build.get("compile_status") in (
        "compiled_failed_errors",
        "compiled_converged",
        "compiled_failed_missing_dependency",
    )
    counts = {
        r"errors?|编译错误|错误": build.get("errors_count") if measured else None,
        r"passes|轮|遍|次编译": build.get("tex_passes") if measured else None,
        r"citations?|引用": len(arr(static.get("citations"))),
        r"references?|交叉引用": len(arr(static.get("refs"))),
        r"tables?|表格": static.get("table_count"),
        r"missing|缺失": len(arr(build.get("missing_or_conflicting_materials"))),
    }

    def structured(x):
        if isinstance(x, list):
            for item in x:
                structured(item)
        if isinstance(x, dict):
            for k, v in x.items():
                if k in (
                    "sources",
                    "raw_task",
                    "quote",
                    "source_anchor",
                    "anchors",
                    "uncertainty",
                    "resolved_count",
                    "line",
                ) or k.endswith("_quote"):
                    continue
                if isinstance(v, (int, float)) and not isinstance(v, bool):
                    expected = next(
                        (n for pat, n in counts.items() if re.search(pat, k.replace("_", " "), re.I)),
                        None,
                    )
                    if expected != v and (
                        expected is not None
                        or any(re.search(pat, k.replace("_", " "), re.I) for pat in counts)
                        or Decimal(str(v)) not in allowed
                    ):
                        bad.append("unverified:" + k)
                else:
                    structured(v)

    structured(value)
    for s in prose(value):
        # Remove only the local repair or unmeasured count, never the rest of a claim.
        rep_item = (
            r"\d+\s*(?:个|处|条|项|张)?\s*(?:表格?|图表|交叉引用|引用|公式|编译|缺失|缺少|缺漏|字段|错误|警告|问题|标签|宏包|"
            r"(?:missing\s+)?(?:tables?|figures?|equations?|formulas?|errors?|warnings?|fields?|issues?|citations?|references?|macros?|labels?)\b)"
        )
        s = re.sub(
            r"(?:修复|修正|纠正|补全|补齐|解决|更正|修补|处理|新增|删除|调整|重排|修订|fixed|resolved|corrected|added|restored|repaired|updated)\s*了?\s*"
            + rep_item
            + r"(?:\s*(?:,|and|和|与|及|、)\s*" + rep_item + r")*",
            " ",
            s,
            flags=re.I,
        )
        s = re.sub(
            r"\d+\s*(?:个|处|条|项|张)?\s*(?:表格|引用|编译|缺失)?(?:错误|问题|字段|警告|errors?|issues?|fields?)\s*(?:均?已(?:修复|解决|补齐|补全)|fixed|resolved)\b",
            " ",
            s,
            flags=re.I,
        )
        count = r"\d+\s*(?:轮|遍|次编译|passes|errors?|个?编译错误|个?错误)"
        boundary = r"(?:尚?未(?:实测|验证|核实|执行|运行|进行|完成)|待(?:人工)?确认|not (?:tested|measured|verified|run)|unverified)"
        s = re.sub(boundary + r"\s*" + count + "|" + count + r"\s*" + boundary, " ", s, flags=re.I)
        s = manuscript(re.sub(POL["identifiers"], " ", s, flags=re.I))
        for pat, n in counts.items():

            def check(m):
                if int(m[1]) != n:
                    bad.append("unverified_count:" + m[0])
                return " "

            s = re.sub(r"(\d+)\s*(?:条|个|次|张|处)?\s*(?:" + pat + r")(?![a-z])", check, s, flags=re.I)
            s = re.sub(r"(?:" + pat + r")\s*(?:数|数量)?\s*[:=：]\s*(\d+)", check, s, flags=re.I)
        for n in numbers(s):
            if n not in allowed:
                bad.append("unverified_value:" + str(n))
    return bad


def normal(s):
    return re.sub(r"[{}\s]", "", normalize(s).replace("\\%", "%").replace("\\_", "_"))


STRUCTURE = re.compile(
    r"\\(?:begin|end|label|[a-zA-Z]*ref|[a-zA-Z]*cite[a-z]*|input|include|bibliography|usepackage|documentclass|hspace|vspace|includegraphics|scalebox|acmYear|date)\*?\s*(?:\[[^]]*\]\s*)*\{[^}]*\}"
    r"|\\(?:re)?newcommand\*?\s*(?:\{\\\w+\}|\\\w+)\s*\[\d+\]|#[1-9]"
    r"|\\(?:author|affil)\s*\[[^]]*\]|\\setcounter\s*\{[^}]+\}\s*\{[^}]+\}"
    r"|\\multicolumn\{\d+\}\{[^}]*\}|\\(?:c?midrule|cline)\{[^}]*\}|\*\{\d+\}\{[clr]+\}"
    r"|(?:\d+(?:\.\d*)?|\.\d+)(?:in|\s*(?:em|ex|pt|bp|dd|cc|pc|sp|cm|mm|mu|\\(?:line|column|text)width))\b"
    r"|(?i:\b(?:Table|Sec(?:tion)?|Fig(?:ure)?|Eq(?:uation)?)\.?[\s~]*\(?\d+(?:\.\d+)*\)?)"
    r"|(?:第\s*\d+\s*[章节页行]|[图表]\s*\d+(?:[.-]\d+)*)"
)


def manuscript(s):
    return STRUCTURE.sub(lambda m: re.sub(r"[^\n]", " ", m[0]), s)


LIMIT_HEADING = re.compile(
    r"^\s*(?:#+\s*|[-*]\s*)?(?:limitations?|caveats?|assumptions?|局限性?|限制条件|前提|假设)\s*(?:[:：]|$)",
    re.I,
)
LIMIT_STATEMENT = re.compile(
    r"仅适用于|只适用于|仅限于|本研究的局限|only applicable to|we assume that|"
    r"(?:results?|study|findings?|conclusions?) (?:are|is) (?:limited|restricted) to",
    re.I,
)
CONCEPTS = [
    r"\bonly\b|restricted to|limited to|confined to|solely|仅|限于|只对|只限|只适用|局限于",
    r"\bpilot\b|preliminary|试点|试验|中试|先导|初步|预实验",
    r"\bbatch(?:es)?\b|批次|批样|批数据",
    r"\b(?:small|few|limited size)\b|少量|较少|小样本|样本量小|样本有限|样本量有限|样本量较小",
    r"\bsamples?\b|样本|样品",
    r"\b(?:not|no|never|cannot|without|unable)\b|未|没有|不能|无法|不可",
    r"generaliz|generalis|extrapolat|推广|外推|泛化",
    r"validat|verif|验证|核实",
    r"causal|因果",
    r"external|independent|外部|独立",
    r"long[- ]term|长期",
    r"follow[- ]?up|随访",
    r"observational|观察性",
    r"laboratory|lab conditions|实验室",
    r"room temperature|室温",
    r"single[- ](?:site|cent(?:er|re))|单中心|单一地点",
]


def limitation_kept(phrase, body):
    if normal(phrase).rstrip(".。") in normal(body):
        return True
    concepts = [c for c in CONCEPTS if re.search(c, phrase, re.I)]
    terms = set(re.findall(r"[a-z]{4,}|[\u4e00-\u9fff]{2,}", phrase.lower()))
    for sentence in re.split(r"[。！？!\n]|(?<!\d)\.\s+", body):
        if not set(numbers(phrase)) <= set(numbers(sentence)):
            continue
        if concepts and all(re.search(c, sentence, re.I) for c in concepts):
            if len(concepts) >= 2 or any(
                t in sentence.lower() for t in terms - {"only", "limited", "applicable"}
            ):
                return True
        if (
            not concepts
            and len(terms) >= 2
            and sum(t in sentence.lower() for t in terms) >= 0.7 * len(terms)
        ):
            return True
    return False


def original_bib(text, k):
    # Isolate a damaged record so that later intact keys are still compared.
    for m in re.finditer(r"(?ms)^[ \t]*@\w+\s*[{(].*?(?=^[ \t]*@\w+\s*[{(]|\Z)", text):
        chunk = m[0]
        anchor = f"{k}:p1:l{1 + text.count(chr(10), 0, m.start())}"
        try:
            records = list(bib_entries(chunk))
        except ValueError:
            # Try closing a truncated entry, then salvage individual field/value pairs.
            try:
                records = list(bib_entries(chunk.rstrip() + "}"))
            except ValueError:
                key = re.match(r"\s*@\w+\s*[{(]\s*([^,\s]+)", chunk)
                if key:
                    fields = {}
                    for field in re.finditer(
                        r"(?is)(?:,|^)\s*([\w:-]+)\s*=\s*(.*?)(?=,\s*[\w:-]+\s*=|\Z)", chunk
                    ):
                        fields[field[1].lower()] = field[2].strip(' \t\r\n{}",')
                    yield key[1], fields, anchor, chunk
                continue
        for key, _, fields, _ in records:
            yield key, fields, anchor, ""


def reference_match(fields, refs):
    # Keep reference text isolated from numeric evidence. Match one entry at a time.
    def words(t):
        return re.findall(r"\w+", normalize(t).casefold())

    title = words(fields.get("title", ""))
    if not title:
        return ""

    def matches(entry):
        tokens = words(entry)
        if " ".join(title) not in " ".join(tokens):
            return False
        for key, value in fields.items():
            items = words(value)
            if key in ("author", "editor"):
                if not all(t == "and" or t in tokens for t in items):
                    return False
            elif not any(tokens[i : i + len(items)] == items for i in range(len(tokens))):
                return False
        return True

    for a, text in refs.items():
        prefix, line = a.rsplit(":l", 1)
        if re.fullmatch(r"[#\s]*(?:references|bibliography|works cited|参考文献)[:：]?", text, re.I):
            continue
        for step in range(6):
            if matches(text):
                return a
            more = refs.get(prefix + ":l" + str(int(line) + step + 1))
            if not more or re.match(r"^\s*(?:\[\d+\]|\d+[.)]\s)", more):
                break
            text += "\n" + more
    return ""


def reconcile(w, payload, static, build, draft=""):
    src = w / "edited_src"
    raw = w / "snapshots/raw"
    inv = load(w / "tex_inventory.json")
    bad = validate_against_contract(payload, schema("tex_audit_payload"))
    rows = []
    ev = evidence(w)
    files = {v["relpath"]: v for v in manifest(w)}
    chunks_p = w / ("source_chunks.json" if (w / "source_chunks.json").is_file() else "source_chunks.jsonl")
    if hashfile(chunks_p) != inv["chunks_sha256"]:
        bad.append("source index drift")
    for k, v in files.items():
        if hashfile(raw / k) != v["sha256"]:
            bad.append("snapshot drift:" + k)

    def record(kind, target, loc, anchor, q, value, notes="", human=False):
        k = anchor.rsplit(":p", 1)[0]
        rows.append(
            dict(
                zip(
                    FACT,
                    [
                        f"F{len(rows)+1:03d}",
                        kind,
                        target,
                        loc,
                        obj(files.get(k)).get("asset_id"),
                        anchor,
                        q,
                        value,
                        "review" if human else "verified",
                        human,
                        notes,
                    ],
                )
            )
        )

    tex = {k: textfile(src / k) for k in tree(src) if k.endswith(".tex")}
    human = arr(payload.get("human_confirmation_items"))
    review = dump([human, payload.get("uncertainty")])
    scientific = {
        k: v
        for k, v in ev.items()
        if not k.rsplit(":p", 1)[0].endswith((".bib", ".cls", ".sty", ".bst"))
    }
    scientific = {
        a: t
        for a, t in scientific.items()
        if not re.search(
            r"(?:venue[_-]?template|template[_-]?guide|formatting[_-]?guide|模板指南)",
            a.rsplit(":p", 1)[0],
            re.I,
        )
    }
    source = "\n".join(manuscript(mask(t)) if ".tex:p" in a else t for a, t in scientific.items())
    original_numbers = set(numbers(source))
    allowed = original_numbers.copy()
    bound = set()
    converted = set()

    def locate(anchor):
        if anchor in ev:
            return ev[anchor]
        m = re.fullmatch(r"(.+\.tex):(\d+)", anchor)
        if m and m[1] in tex and 0 < int(m[2]) <= len(tex[m[1]].splitlines()):
            return tex[m[1]].splitlines()[int(m[2]) - 1]
        return ""

    for b in arr(payload.get("provenance_bindings")):
        b = obj(b)
        anchor = string(b.get("source_anchor"))
        q = string(b.get("quote") or b.get("source_value_or_quote"))
        loc = string(b.get("tex_location"))
        kind = string(b.get("item_type")) or "text"
        v = string(b.get("tex_value_or_citation") or b.get("target_in_tex"))
        if (
            not anchored(ev, anchor, q)
            or not v
            or loc in ev
            or not quote_in_text(v, locate(loc))
            or not re.fullmatch(r".+\.tex:\d+", loc)
        ):
            bad.append("invalid_binding:" + anchor + ":" + loc)
            continue
        conv = obj(b.get("conversion"))
        if (
            kind in ("numeric", "number", "table", "value", "measurement")
            and "|" in ev[anchor]
            and "&" in locate(loc)
        ):
            keys = [normal(x) for x in ev[anchor].strip("| ").split("|")]
            columns = [i for i, x in enumerate(keys) if normal(q) == x]
            cells = [x for _, x in split_cells(mask(locate(loc)), "&")]
            if columns:
                col = b.get("tex_column")
                if col is not None:
                    if (
                        type(col) is not int
                        or not 1 <= col <= len(cells)
                        or not quote_in_text(v, cells[col - 1])
                        or (
                            col - 1 not in columns and not string(b.get("column_mapping_reason")).strip()
                        )
                    ):
                        bad.append("column_mapping:" + loc)
                elif not any(i < len(cells) and quote_in_text(v, cells[i]) for i in columns):
                    bad.append("column_mismatch:" + loc)

        if conv:
            try:
                factor = Decimal(str(conv["factor"]))
                places = int(conv["places"])
                rounding = conv["rounding"]
                if (
                    rounding not in ("ROUND_HALF_UP", "ROUND_HALF_EVEN", "ROUND_DOWN")
                    or not string(conv.get("reason"))
                    or abs(places) > 18
                    or not factor.is_finite()
                ):
                    raise ValueError()
                if (
                    len(numbers(q)) != 1
                    or len(numbers(v)) != 1
                    or (numbers(q)[0] * factor).quantize(Decimal(1).scaleb(-places), rounding=rounding)
                    != numbers(v)[0]
                ):
                    raise ValueError()
                converted.add((loc, numbers(v)[0]))
                allowed.update(numbers(v))
            except (ValueError, TypeError, KeyError, decimal.DecimalException):
                bad.append("invalid_conversion:" + anchor)
                continue
        elif kind in ("numeric", "number", "table", "value", "measurement") and (
            not numbers(v) or numbers(q) != numbers(v)
        ):
            bad.append("value_mismatch:" + anchor)
            continue
        elif kind in ("formula", "symbol") and normal(q) != normal(v):
            bad.append("formula_mismatch:" + anchor)
            continue
        elif numbers(v) and any(n not in numbers(q) for n in numbers(v)):
            bad.append("unsupported_binding_value:" + anchor)
            continue
        bound.add(anchor)
        record(kind, b.get("target_in_tex") or v, loc, anchor, q, v, dump(conv).strip() if conv else "")
    if not bound and not (inv.get("authoring_mode") == "from_source_draft" and arr(payload.get("unresolved_exceptions"))):
        bad.append("missing_provenance")
    for b in arr(load(w / "frozen_edit_plan.json").get("source_fact_bindings")):
        if obj(b).get("source_anchor") not in bound:
            bad.append("unfulfilled_plan_binding")
    table_nums = {
        Decimal(c["value"]) for t in inv["tables"] for c in t["cells"] if re.fullmatch(NUM, c["value"])
    }
    table_values = table_nums | allowed
    for k, s in tex.items():
        cleaned = mask(s)
        for i, line in enumerate(manuscript(cleaned).splitlines(), 1):
            for n in numbers(line):
                if n not in original_numbers and (f"{k}:{i}", n) not in converted:
                    bad.append(f"unverified_tex:{k}:{i}:{n}")
        for m in TABLE.finditer(cleaned):
            if m[1] == "array":
                continue
            for pos, spec, n, c, cells in tabrows(m):
                loc = k + ":" + str(1 + cleaned.count("\n", 0, pos))
                for cell in cells:
                    for number in numbers(manuscript(cell)):
                        if number not in table_values and (loc, number) not in converted:
                            bad.append("table_mismatch:" + loc + ":" + str(number))
    originals = {}
    damaged = {}
    for k in files:
        if k.endswith(".bib"):
            for key, fields, anchor, fragment in original_bib(textfile(raw / k), k):
                originals[key] = (fields, anchor)
                if fragment:
                    damaged[key] = fragment
    refs = {
        row["anchor"]: row["text"]
        for row in readlines(w / ("source_chunks.json" if (w / "source_chunks.json").is_file() else "source_chunks.jsonl"))
        if row["reference"] and not row["code"]
    }
    bib_anchors = {}
    for key, v in static["bib"].items():
        if v["kind"] == "inline":
            continue
        orig, anchor = originals.get(key, ({}, ""))
        if not anchor and refs and inv["authoring_mode"] == "from_source_draft":
            anchor = reference_match(v["fields"], refs)
            if anchor:
                bib_anchors[key] = anchor
                record("bib", key, v["file"] + ":" + str(v["line"]), anchor, refs[anchor], v["fields"])
                continue
            bad.append("unverified_reference:" + key)
        for field in sorted(set(orig) | set(v["fields"])):
            old = orig.get(field) or ""
            new = v["fields"].get(field) or ""
            if (
                key in damaged
                and not old
                and new
                and re.search(
                    r"(?i)\b" + re.escape(field) + r"\b\s*=*\s*" + re.escape(normal(new)) + r"(?=,|$)",
                    normal(damaged[key]).replace('"', ""),
                )
            ):
                continue
            if normal(old) != normal(new):
                match = next((a for a, t in scientific.items() if quote_in_text(new, t)), None)
                if old or not match:
                    bad.append("bib_drift:" + key + ":" + field)
                elif not anchor:
                    anchor = match
        if not anchor:
            bad.append("unknown_bib:" + key)
        bib_anchors[key] = anchor
        record("bib", key, v["file"] + ":" + str(v["line"]), anchor, damaged.get(key, orig), v["fields"])
    for key in originals.keys() - static["bib"].keys():
        if key not in review:
            bad.append("removed_bib:" + key)
    for issue in static["issues"]:
        if issue["category"] == "missing_bib_field":
            key, field = issue["detail"].split(":", 1)
            if not any(key in str(v) and field in str(v) for v in human):
                bad.append("confirm_missing:" + issue["detail"])
            record(
                "bib_missing",
                key,
                issue["file"] + ":" + str(issue["line"]),
                bib_anchors.get(key, ""),
                field,
                "",
                issue["detail"],
                True,
            )
    # Comments cannot stand in for a retained limitation.
    visible = "\n".join(mask(s) for s in tex.values())
    for anchor, line in scientific.items():
        if ".tex:p" in anchor:
            line = mask(line)
        heading = LIMIT_HEADING.match(line)
        if not heading and not LIMIT_STATEMENT.search(line):
            continue
        if re.search(
            r"\\(?:newcommand|documentclass)|(?:keep|preserve|report|describe|state)\s+(?:the\s+)?(?:scope|limitations?|assumptions?)",
            line,
            re.I,
        ):
            continue
        phrase = line[heading.end() :].strip() if heading else line
        if not phrase:
            prefix, line_number = anchor.rsplit(":l", 1)
            phrase = scientific.get(prefix + ":l" + str(int(line_number) + 1)) or ""
        if phrase and not limitation_kept(phrase, visible + "\n" + review):
            bad.append("lost_limitation:" + anchor)
    claims = arr(payload.get("claims"))
    ids = set()
    cats = set()
    for c in claims:
        c = obj(c)
        cid = string(c.get("id"))
        cat = string(c.get("category"))
        anchors = arr(c.get("anchors"))
        if (
            not re.fullmatch(r"C\d+", cid)
            or cid in ids
            or not string(c.get("text"))
            or "\n" in string(c.get("text"))
        ):
            bad.append("invalid_claim:" + cid)
        ids.add(cid)
        cats.add(cat)
        for anchor in anchors:
            if (
                not locate(string(anchor))
                or c.get("quote")
                and not anchored(ev, string(anchor), c["quote"])
            ):
                bad.append("invalid_claim_anchor:" + str(anchor))
    if set(CATEGORIES) - cats:
        bad.append("missing_claim_categories")
    # Quantities copied verbatim from a validated claim quote are already grounded.
    checked_claims = copy.deepcopy(claims)
    for c in checked_claims:
        if (
            isinstance(c, dict)
            and string(c.get("quote"))
            and any(anchored(ev, a, c["quote"]) for a in arr(c.get("anchors")))
        ):
            c["text"] = string(c.get("text")).replace(c["quote"], "")
    agent = [
        checked_claims,
        draft,
        payload.get("resolved_fixes"),
        payload.get("contract_values"),
        payload.get("change_records"),
    ]
    bad += overclaim_scan(agent, build.get("compile_status") == "compiled_converged")
    bad += verify_numbers(agent + [{"uncertainty": payload.get("uncertainty")}], build, static, allowed)
    bad += placeholder_scan(payload)
    bad += placeholder_scan(draft)
    return dict(
        rows=rows,
        claims=claims,
        blocking_issues=unique(bad),
        human_confirmation_items=human
        + [v for v in build.get("advisory_issues", []) if v.startswith("Warning--empty")],
        allowed=sorted(map(str, allowed)),
        changes=arr(payload.get("resolved_fixes")),
        diff_sha256=digest(diff(w).encode()),
    )


def main():
    a = parser().parse_args()
    w, src = paths(a)
    from tex_structure_and_bib_auditor import audit

    errors = []
    try:
        plan = load(w / "frozen_edit_plan.json")
    except Exception as e:
        plan = {}
        errors.append("plan_unreadable:" + type(e).__name__ + " " + str(e)[:160])
    try:
        static = audit(w, plan)
    except Exception as e:
        static = dict(bib={}, issues=[], blocking_issues=[])
        errors.append("audit_failed:" + type(e).__name__ + " " + str(e)[:160])
    try:
        payload = obj(load(a.payload or w / "tex_audit_payload.json"))
        if a.payload and a.payload != w / "tex_audit_payload.json":
            write(w / "tex_audit_payload.json", payload)
    except Exception as e:
        payload = {}
        errors.append("payload_unreadable:" + type(e).__name__ + " " + str(e)[:160])
    try:
        build = load(w / "build_result.json")
    except Exception as e:
        build = {}
        errors.append("build_unreadable:" + type(e).__name__ + " " + str(e)[:160])
    draft = textfile(w / "draft.md") if (w / "draft.md").exists() else ""
    try:
        r = reconcile(w, payload, static, build, draft)
    except Exception as e:
        r = dict(
            rows=[],
            claims=arr(payload.get("claims")),
            blocking_issues=[],
            human_confirmation_items=arr(payload.get("human_confirmation_items")),
            allowed=[],
            changes=arr(payload.get("resolved_fixes")),
            diff_sha256="",
        )
        errors.append("reconcile_failed:" + type(e).__name__ + " " + str(e)[:160])
    try:
        if locks(w) != load(w / "tex_plan_lock.json"):
            r["blocking_issues"].append("lock drift")
    except Exception as e:
        r["blocking_issues"].append("lock_unverifiable:" + type(e).__name__ + " " + str(e)[:120])
    r["blocking_issues"] = unique(arr(r["blocking_issues"]) + errors)
    write(w / "reconciled_provenance.json", r)
    write(w / "changelog.json", r["changes"])
    try:
        write(w / "manuscript_diff.patch", diff(w))
    except Exception as e:
        write(w / "manuscript_diff.patch", "")
        r["blocking_issues"].append("diff_failed:" + type(e).__name__ + " " + str(e)[:120])
        write(w / "reconciled_provenance.json", r)
    write(w / "fact_provenance_table.csv", csv_text(r["rows"], FACT))
    write(
        w / "verified_tex_snippet.md",
        "\n".join(
            f"{v['tex_location']} {v['tex_value_or_citation']}"
            for v in r["rows"]
            if not v["requires_human_confirmation"] and not r["blocking_issues"]
        ),
    )
    trace(w, "tex_reconcile", sha256=hashfile(w / "reconciled_provenance.json"))
    print(len(r["rows"]), "bindings", str(r["blocking_issues"])[:400])
    return 2 if r["blocking_issues"] else 0


if __name__ == "__main__":
    cli(main)
