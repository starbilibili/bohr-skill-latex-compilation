"""Project the verified dossier into the case's own contract before signing."""

from common import *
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
    "source_chunks.jsonl",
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


def render(inv, st, b, r, plan, draft, limits):
    intro = [
        (
            "工程与模板",
            f"{inv['authoring_mode']} · {plan['main_tex']} · {plan['template_cls']}\n{dump(st['dependencies'])}探测到 "
            + ", ".join(inv["toolchain"]["tools"]),
        ),
        ("导言区与迁移", " → ".join(v["name"] for v in st["packages"]) + "\n" + dump(r["changes"])),
        ("公式、单位与三线表", f"表格环境 {st['table_count']}，逐项修改见 tex_diagnostics_matrix.csv。"),
        (
            "引用与书目",
            f"引用键 {len(st['citations'])}，交叉引用 {len(st['refs'])}。\n" + dump(st["issues"]),
        ),
        (
            "编译与复现",
            f"{b['compile_status']} · {plan['target_engine']} / {plan['bib_backend']} · {b['tex_passes']} 轮\nsh build.sh · build_repro_manifest.json\n"
            + dump(b["root_causes"]),
        ),
        (
            "来源、限制与人工确认",
            "fact_and_citation_audit.csv\n" + dump(limits + r["human_confirmation_items"]),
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


def project(contract, base, extra):
    root = resolve_spec(contract, contract)
    props = obj(root.get("properties"))
    closed = root.get("additionalProperties") is False
    d = {**extra, **base}
    if "summary" in props:
        types = aslist(resolve_spec(props["summary"], contract).get("type"))
        d["summary"] = extra.get("summary") or (
            base["compile_summary"]
            if "object" in types and "string" not in types
            else (
                [base["compile_status"]]
                if "array" in types and "string" not in types
                else base["compile_status"]
            )
        )
    result = {}
    for k, v in d.items():
        if closed and k not in props:
            continue
        if k in props:
            spec = resolve_spec(props[k], contract)
            ts = aslist(spec.get("type"))
            if (
                v is None
                and k not in arr(root.get("required"))
                and "null" not in ts
                and not spec.get("nullable")
            ):
                continue
            if ts == ["string"] and isinstance(v, (list, dict)):
                v = dump(v).strip()
            if ts == ["array"] and isinstance(v, str):
                v = [v]
        result[k] = v
    status_of(result, contract, True)
    return result


def brief(status, b, r):
    first = next(iter(r["changes"]), "见修改清单")
    review = next(iter(r["human_confirmation_items"]), "见报告")

    def short(v, n):
        return str(v).replace("\n", " ").encode()[:n].decode("utf8", "ignore")

    return f"""{status} · {b['compile_status']}
改动 {short(obj(first).get('detail') or first,40)}
待核 {short(review,44)}
在 /app/output/ 查看 manuscript_src/、result.json、report.md、tex_diagnostics_matrix.csv、fact_and_citation_audit.csv、tool_trace.json、final_reply_brief.md。复跑 sh build.sh。
"""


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
    write(o / "result.json", result)
    write(o / "report.md", report)
    write(o / "final_reply_brief.md", brief("partial", b, r))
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
    write(o / "tool_trace.json", readlines(w / "tool_trace.jsonl"))
    print("partial pending eight gates")


if __name__ == "__main__":
    cli(main)
