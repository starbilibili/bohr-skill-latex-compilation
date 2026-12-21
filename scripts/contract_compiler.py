"""Project the verified dossier into the case's own contract before signing."""

from common import *
from bounded_result import sync_bounded_result
from harness_core.common_schema import prune_closed as _card_a_prune, with_status as _card_a_with_status
from source_fact_reconciler import FACT, verify_numbers

DIAG = "issue_id,stage,severity,category,root_cause_group,file,line,symbol_or_macro,detail,fix_status,linked_claim".split(
    ","
)
ART = ["build.sh", "build_repro_manifest.json", "manuscript_diff.patch"]
STAGES = [
    "snapshot_manifest.json",
    "tex_inventory.json",
    "static_audit_report.json",
    "build_result.json",
    "reconciled_provenance.json",
    "source_chunks.json",
    "tex_plan_lock.json",
    "tex_audit_payload.json",
    "rollback_verification.json",
    "changelog.json",
    "fact_provenance_table.csv",
    *ART,
]


def fingerprints(w):
    return {k: hashfile(w / k) for k in STAGES + ["draft.md"] if (w / k).is_file()}


def matrix(static, b, fixes):
    rows = []
    for stage, seq in [("static", static["issues"]), ("build", b["diagnostics"]), ("edit", fixes)]:
        for item in seq:
            d = obj(item).copy() or {"detail": str(item)}
            d.setdefault("issue_id", "I%03d" % (len(rows) + 1))
            d.setdefault("stage", stage)
            d.setdefault("fix_status", "resolved" if stage == "edit" else "review")
            d.setdefault("severity", "info")
            d.setdefault("root_cause_group", d["issue_id"])
            rows.append(d)
    return csv_text(rows, DIAG)


def claim_line(c):
    a = arr(c.get("anchors"))
    tail = " …(+%d)" % (len(a) - 12) if len(a) > 12 else ""
    return f"[{c['id']}] {c['text']} " + " | ".join(a[:12]) + tail


def md_table(headers, rows):
    def cell(v):
        return str(v).replace("|", "\\|").replace("\n", " ")

    out = ["| " + " | ".join(headers) + " |", "|" + "---|" * len(headers)]
    out += ["| " + " | ".join(cell(v) for v in row) + " |" for row in rows]
    return "\n".join(out)


def bullet(v, limit=160):
    d = obj(v)
    s = string(d.get("detail") or d.get("fix") or d.get("action")) or (
        json.dumps(v, ensure_ascii=False, separators=(",", ":")) if not isinstance(v, str) else v
    )
    s = " ".join(s.split())
    return s if len(s) <= limit else s[: limit - 1] + "…"


def render(inv, st, b, r, plan, draft, limits):
    deps = md_table(
        ["文件", "直接依赖"],
        [(k, ", ".join(v) or "无") for k, v in st["dependencies"].items()],
    )
    pkgs = md_table(
        ["宏包", "来源", "行", "选项"],
        [(p["name"], p["file"], p["line"], ",".join(p["options"]) or "-") for p in st["packages"]],
    )
    changes = "\n".join("- " + bullet(v) for v in r["changes"]) or "- 本次无源码改动。"
    issues = st["issues"]
    issue_table = md_table(
        ["位置", "类别", "级别", "摘要"],
        [
            (f"{v['file']}:{v['line']}", v["category"], v["severity"], bullet(v.get("detail"), 80))
            for v in issues[:20]
        ],
    )
    issue_tail = (
        f"\n共 {len(issues)} 条，其余见 static_audit_report.json 与 tex_diagnostics_matrix.csv。"
        if len(issues) > 20
        else "\n完整清单见 static_audit_report.json。"
    )
    causes = "\n".join(
        "- " + bullet(f"{v.get('file', '')}:{v.get('line', 0)} {v.get('category', '')} {v.get('detail', v)}")
        for v in b["root_causes"][:12]
    ) or "- 无编译根因记录。"
    review = "\n".join("- " + bullet(v) for v in (limits + r["human_confirmation_items"])[:16])
    review_tail = "\n逐项来源与待核字段见 fact_and_citation_audit.csv。"
    intro = [
        (
            "工程与模板",
            f"{inv['authoring_mode']} · 主稿 {plan['main_tex']} · 模板 {plan['template_cls']}\n\n"
            + deps
            + "\n\n探测到工具："
            + (", ".join(inv["toolchain"]["tools"]) or "无"),
        ),
        (
            "导言区与迁移",
            "加载顺序：" + (" → ".join(v["name"] for v in st["packages"]) or "无") + "\n\n"
            + pkgs
            + "\n\n修改对照：\n"
            + changes,
        ),
        ("公式、单位与三线表", f"表格环境 {st['table_count']}，逐项修改见 tex_diagnostics_matrix.csv。"),
        (
            "引用与书目",
            f"引用键 {len(st['citations'])}，交叉引用 {len(st['refs'])}。\n\n" + issue_table + issue_tail,
        ),
        (
            "编译与复现",
            f"{b['compile_status']} · {plan['target_engine']} / {plan['bib_backend']} · {b['tex_passes']} 轮 · {b['errors_count']} 错误\n\n"
            + causes
            + "\n\n复跑：sh build.sh；版本与逐轮哈希见 build_repro_manifest.json。",
        ),
        (
            "来源、限制与人工确认",
            review + review_tail,
        ),
        (
            "证据链与回滚",
            "~~~mermaid\ngraph LR\n Sources --> TeX --> Engine --> Review\n Bib --> Engine\n Review --> TeX\n~~~\n--rollback-verify 详见 tool_trace.json。manuscript_diff.patch SHA-256 "
            + r["diff_sha256"],
        ),
    ]
    return (
        "# LaTeX 交付记录\n\n"
        + compact(draft)
        + "\n\n"
        + "\n\n".join(f"## {i}. {h}\n\n{body}" for i, (h, body) in enumerate(intro, 1))
        + "\n\n"
        + "\n".join(claim_line(c) for c in r["claims"])
        + "\n"
    )


_DROP = object()


def merge_spec(spec, contract, value, depth=0):
    spec = resolve_spec(spec, contract)
    if not isinstance(spec, dict) or depth > 24:
        return spec
    out = {k: v for k, v in spec.items() if k not in ("allOf", "anyOf", "oneOf")}
    branches = list(arr(spec.get("allOf")))
    for key in ("anyOf", "oneOf"):
        opts = [resolve_spec(o, contract) for o in arr(spec.get(key))]
        if opts:
            def score_branch(o):
                if isinstance(o, bool):
                    return (1 if o else -1, 0, 0, 0)
                ts = aslist(o.get("type"))
                type_ok = not ts or any(
                    t in TYPES
                    and isinstance(value, TYPES[t])
                    and not (isinstance(value, bool) and t in ("number", "integer"))
                    for t in ts
                )
                valid_ok = int(not validate_against_contract(value, o))
                if isinstance(value, dict):
                    rp = obj(o.get("properties"))
                    req = arr(o.get("required"))
                    req_hit = sum(1 for rk in req if rk in value)
                    prop_hit = sum(1 for pk in rp if pk in value)
                else:
                    req_hit = prop_hit = 0
                non_null = int(ts != ["null"] and value is not None)
                return (valid_ok, int(type_ok), req_hit, prop_hit + non_null)

            branches.append(max(opts, key=score_branch))
    for branch in branches:
        merged = merge_spec(branch, contract, value, depth + 1)
        if merged is False:
            return False
        if not isinstance(merged, dict):
            continue
        out["properties"] = {**obj(out.get("properties")), **obj(merged.get("properties"))}
        out["required"] = unique(arr(out.get("required")) + arr(merged.get("required")))
        if "type" not in out and "type" in merged:
            out["type"] = merged["type"]
        if merged.get("additionalProperties") is False:
            out["additionalProperties"] = False
        for k in ("items", "nullable", "enum", "const", "pattern"):
            if k in merged and k not in out:
                out[k] = merged[k]
    return out


def project(contract, base, extra):
    d = {**extra, **base}
    root = merge_spec(contract, contract, d)
    root = root if isinstance(root, dict) else {}
    props = obj(root.get("properties"))
    required = arr(root.get("required"))
    closed = root.get("additionalProperties") is False
    if "summary" in props:
        spec = merge_spec(props["summary"], contract, d.get("summary"))
        types = aslist(spec.get("type")) if isinstance(spec, dict) else []
        d["summary"] = extra.get("summary") or (
            base["compile_summary"]
            if "object" in types and "string" not in types
            else (
                [base["compile_status"]]
                if "array" in types and "string" not in types
                else base["compile_status"]
            )
        )

    def cast(v, spec, req):
        spec = merge_spec(spec, contract, v)
        if spec is False:
            return _DROP
        if spec is True or not isinstance(spec, dict):
            return v
        ts = [t for t in aslist(spec.get("type")) if t != "null"]
        nullable = "null" in aslist(spec.get("type")) or spec.get("nullable")
        if v is None and not req and not nullable:
            return _DROP
        if ts == ["string"] and isinstance(v, (list, dict)):
            v = json.dumps(v, ensure_ascii=False, separators=(",", ":"))
        if ts == ["array"] and isinstance(v, str):
            v = [v]
        if isinstance(v, dict):
            sub = obj(spec.get("properties"))
            closed_sub = spec.get("additionalProperties") is False
            req_sub = arr(spec.get("required"))
            out = {}
            for k, x in v.items():
                if closed_sub and k not in sub:
                    continue
                y = cast(x, sub[k] if k in sub else spec.get("additionalProperties", True), k in req_sub)
                if y is not _DROP:
                    out[k] = y
            return out
        if isinstance(v, list):
            out = []
            for x in v:
                y = cast(x, spec.get("items", True), True)
                if y is not _DROP:
                    out.append(y)
            return out
        return v

    result = {}
    for k, v in d.items():
        if closed and k not in props:
            continue
        y = cast(v, props.get(k, True), k in required)
        if y is not _DROP:
            result[k] = y
    status_of(result, contract, True)
    if "unevaluatedProperties" in json.dumps(contract):
        result = _card_a_prune(result, contract, contract)
    return result


def brief(status, b, r, output_dir=None):
    out = str(output_dir) if output_dir else "输出目录"
    changes = arr(r.get("changes"))
    first = next(iter(changes), None)
    detail = obj(first).get("detail") or first or "见修改清单"
    review = next(iter(arr(r.get("human_confirmation_items"))), "无待核项")
    limit = next(iter(arr(b.get("missing_or_conflicting_materials"))), "版面与语义仍需作者复核")
    head = f"{status} · {b['compile_status']} · {b['tex_passes']} 轮 TeX · {b['errors_count']} 错误\n"
    tail = f"产物：{out}/result.json、report.md、manuscript_src/；复跑 sh build.sh；门禁见 work/gate_report.json。\n"
    for caps in ((120, 100, 100), (60, 50, 50), (30, 25, 25), (0, 0, 0)):
        middle = ""
        if caps[0]:
            middle = (
                f"核心改动（{len(changes)} 项）：{bullet(detail, caps[0])}\n"
                f"对账 {len(arr(r.get('rows')))} 条；待人工确认：{bullet(review, caps[1])}\n"
                f"边界：{bullet(limit, caps[2])}\n"
            )
        s = head + middle + tail
        if len(s) <= 1500 and estimate_tokens(s) <= 400:
            return s
    return head + tail


def main():
    p = parser()
    p.add_argument("--append-missing-claims", action="store_true")
    p.add_argument("--projection")
    a = p.parse_args()
    w, src = paths(a)
    o = a.output
    plan = locked(w)
    case = load(a.case)
    notes = []
    contract = discover_output_contract(case, notes)
    inv, st, b, r, payload = [
        load(w / (k + ".json"))
        for k in (
            "tex_inventory",
            "static_audit_report",
            "build_result",
            "reconciled_provenance",
            "tex_audit_payload",
        )
    ]
    notes.extend(b.get("advisory_issues", []))
    proj = a.projection or "{}"
    extra = {
        **obj(payload.get("contract_values")),
        **obj(json.loads(proj) if proj.strip().startswith("{") else load(Path(proj).resolve())),
    }
    draft = a.draft_report or w / "draft.md"
    draft = textfile(draft) if draft.exists() else ""
    if a.append_missing_claims:
        draft = "\n".join(s for s in draft.splitlines() if not re.match(r"^\[C\d+\]", s))
    missing = (
        inv["limits"] + b["missing_or_conflicting_materials"] + arr(payload.get("unresolved_exceptions"))
    )
    limits = (
        aslist(payload.get("uncertainty"))
        + missing
        + inv["advisory_issues"]
        + notes
        + ["版面和语义仍需作者复核。"]
    )
    base = dict(
        case_id=case["case_id"],
        authoring_mode=inv["authoring_mode"],
        compile_status=b["compile_status"],
        compile_summary={
            k: b[k] for k in ("compile_status", "tex_passes", "errors_count", "converged", "root_causes")
        },
        static_diagnostics_summary=dict(
            issues=st["issues"], tables=st["table_count"], citations=len(st["citations"])
        ),
        provenance_summary=dict(rows=len(r["rows"]), blocking_issues=r["blocking_issues"]),
        template_compliance=dict(template=plan["template_cls"], fields=plan["template_required_fields"]),
        reproducibility_manifest="build_repro_manifest.json",
        editable_source_files=["manuscript_src/" + k for k in tree(src)],
        human_confirmation_items=r["human_confirmation_items"],
        missing_or_conflicting_materials=missing,
        claims=r["claims"],
        sources=inv["files"],
        uncertainty=limits,
        change_records=r["changes"],
        diff="manuscript_diff.patch",
    )
    result = project(contract, base, extra)
    report = render(inv, st, b, r, plan, draft, limits)
    candidate = dict(
        result=result,
        base=base,
        report=report,
        extra=extra,
        draft=draft,
        hashes=fingerprints(w),
        advisory_issues=notes,
    )
    write(w / "candidate.json", candidate)
    sync_bounded_result(o, result, result, contract)
    write(o / "report.md", report)
    write(o / "final_reply_brief.md", brief("partial", b, r, o))
    write(o / "tex_diagnostics_matrix.csv", matrix(st, b, r["changes"]))
    write(o / "fact_and_citation_audit.csv", (w / "fact_provenance_table.csv").read_bytes())
    replicate(src, o / "manuscript_src")
    for k in ART:
        write(o / k, (w / k).read_bytes())
    preview = o / "compiled_preview"
    if preview.exists() and not preview.is_symlink():
        shutil.rmtree(preview)
    if b["compile_status"] == "compiled_converged":
        for k in b["preview"]:
            write(safe(o, "compiled_preview/" + Path(k).name), safe(w / "tex_build", k).read_bytes())
    trace(w, "tex_contract", candidate_sha256=hashfile(w / "candidate.json"), hashes=candidate["hashes"])
    trace_src = w / ("stage_trace.json" if (w / "stage_trace.json").is_file() else "tool_trace.jsonl")
    write(o / "tool_trace.json", readlines(trace_src))
    print("partial pending eight gates")


if __name__ == "__main__":
    cli(main)
