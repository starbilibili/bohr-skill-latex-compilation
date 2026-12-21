"""S13 single-entry stateless runner: Card A harness_core + LaTeX authoring & compilation adapter."""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
from pathlib import Path
from types import SimpleNamespace
from typing import Any

SCRIPTS_DIR = Path(__file__).resolve().parent
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import common
import consistency_auditor
import contract_compiler
import inspect_tex_source
import source_fact_reconciler
import tex_compiler_runner
import tex_project_inventory
import tex_structure_and_bib_auditor
from bounded_result import MAX_RESULT_BYTES, compact_result, sync_bounded_result
from harness_core.bounded_io import (
    BRIEF_MAX_CHARS,
    BRIEF_MAX_TOKENS,
    estimate_tokens,
    read_json,
    sha256_file,
    write_atomic,
    write_json,
)
from harness_core.common_schema import discover_output_contract, validate_against_contract
from harness_core.error_accumulator import ErrorAccumulator
from harness_core.skill_runner import PipelineAdapter, PipelineContext, run_cli


def _infer_engine_and_bib(inv: dict[str, Any], src: Path) -> tuple[str, str, str, list[str], list[str], list[str]]:
    main = inv["main_tex"]
    body = common.textfile(src / main) if (src / main).is_file() else ""
    cls_m = re.search(r"\\documentclass\s*(?:\[[^]]*\])?\s*\{([^}]+)\}", body)
    cls = cls_m[1].strip() if cls_m else "article"
    engine = (
        "lualatex"
        if re.search(r"\\directlua|\\usepackage(?:\[[^]]*\])?\{[^}]*(?:luacode|luatex)", body)
        else "xelatex"
        if re.search(r"fontspec|ctex|xeCJK", body)
        else "pdflatex"
    )
    bib_files = sorted(v["relpath"] for v in inv.get("files", []) if v["relpath"].endswith(".bib"))
    biblatex_opt = re.search(r"\\usepackage\s*\[([^]]*)\]\s*\{[^}]*biblatex[^}]*\}", body)
    if biblatex_opt and re.search(r"backend\s*=\s*bibtex", biblatex_opt.group(1), re.I):
        backend = "bibtex"
    elif re.search(r"\\usepackage.*biblatex|\\addbibresource", body):
        backend = "biber"
    elif bib_files or "\\bibliography" in body:
        backend = "bibtex"
    else:
        backend = "none"
    subfiles = sorted(k for k in inv.get("dependencies", {}) if k.endswith(".tex") and k != main)
    packages = sorted(
        {
            n.strip()
            for s in re.findall(
                r"\\(?:usepackage|RequirePackage)\s*(?:\[[^]]*\])?\s*\{([^}]+)\}", body
            )
            for n in s.split(",")
            if n.strip()
        }
    )
    return cls, engine, backend, subfiles, bib_files, packages


def _find_auto_bindings(
    w: Path, src: Path, inv: dict[str, Any], limit: int = 4
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Extract only genuine verbatim bindings from source chunks to edited .tex lines; never fabricate."""
    ev = source_fact_reconciler.evidence(w)
    tex_files = {k: common.textfile(src / k).splitlines() for k in common.tree(src) if k.endswith(".tex")}
    plan_bindings: list[dict[str, Any]] = []
    payload_bindings: list[dict[str, Any]] = []
    used_anchors: set[str] = set()

    # Prefer non-bib, non-tex prose/csv sources first, then fallback to verbatim tex source lines
    def chunk_rank(item: tuple[str, str]) -> tuple[int, str]:
        a, _ = item
        fname = a.rsplit(":p", 1)[0]
        if fname.endswith((".bib", ".cls", ".sty", ".bst")):
            return (9, a)
        if fname.lower() in ("case.json", "task.md"):
            return (3, a)
        if not fname.endswith(".tex"):
            return (0, a)
        return (1, a)

    for anchor, quote in sorted(ev.items(), key=chunk_rank):
        if len(payload_bindings) >= limit:
            break
        fname = anchor.rsplit(":p", 1)[0]
        if fname.endswith((".bib", ".cls", ".sty", ".bst")):
            continue
        q = common.string(quote)
        if len(q) < 4 or q.startswith("%"):
            continue
        for tfile, tlines in tex_files.items():
            matched_loc = ""
            matched_val = ""
            for lno, tline in enumerate(tlines, 1):
                clean = tex_structure_and_bib_auditor.mask(tline).strip()
                if not clean:
                    continue
                if source_fact_reconciler.quote_in_text(q, clean):
                    matched_loc = f"{tfile}:{lno}"
                    matched_val = q
                    break
                # Check if a key value/token from a CSV/MD row appears verbatim in clean
                if "|" in q:
                    cells = [c.strip() for c in q.split("|") if len(c.strip()) >= 3]
                    hit = next((c for c in cells if source_fact_reconciler.quote_in_text(c, clean)), "")
                    if hit:
                        matched_loc = f"{tfile}:{lno}"
                        matched_val = hit
                        break
            if matched_loc and anchor not in used_anchors:
                used_anchors.add(anchor)
                plan_bindings.append(
                    {"source_anchor": anchor, "quote": q, "tex_location": matched_loc}
                )
                payload_bindings.append(
                    {
                        "item_type": "text",
                        "source_anchor": anchor,
                        "quote": q,
                        "tex_location": matched_loc,
                        "tex_value_or_citation": matched_val,
                    }
                )
                break
    return plan_bindings, payload_bindings


def s13_inventory_fn(ctx: PipelineContext, acc: ErrorAccumulator) -> dict[str, Any]:
    stdlib_only = os.environ.get("S13_STDLIB_ONLY") == "1"
    ns = SimpleNamespace(
        work=ctx.work_dir,
        src=ctx.work_dir / "edited_src",
        input=ctx.input_dir,
        output=ctx.output_dir,
        case=ctx.case_path,
        task=ctx.task_path if ctx.task_path and ctx.task_path.is_file() else (ctx.input_dir / "task.md"),
        exclude=[],
        stdlib_only=stdlib_only,
    )
    tex_project_inventory.inventory(ns)
    inv = common.load(ctx.work_dir / "tex_inventory.json")

    for lim in inv.get("limits", []):
        acc.add_warning("INPUT_LIMIT", str(lim), path="$I")
    for iss in inv.get("issues", []):
        acc.add_warning("TEX_GRAPH_ISSUE", str(iss), path="$I")

    # Build Card A compatible data_inventory.json & rule_chunks.json for inspect/StateManager
    tables_out: list[dict[str, Any]] = []
    for idx, tbl in enumerate(inv.get("tables", []), 1):
        tid = f"T{idx:02d}"
        cells = tbl.get("cells", [])
        max_r = max((c.get("row", 0) for c in cells), default=0)
        max_c = max((c.get("column", 0) for c in cells), default=0)
        grid: list[list[str]] = [[""] * max_c for _ in range(max_r)]
        for c in cells:
            r_i, c_i = c.get("row", 1) - 1, c.get("column", 1) - 1
            if 0 <= r_i < max_r and 0 <= c_i < max_c:
                grid[r_i][c_i] = str(c.get("value", ""))
        headers = grid[0] if grid else [f"col_{i+1}" for i in range(max_c)]
        rows = [dict(zip(headers, row)) for row in grid[1:]] if len(grid) > 1 else []
        cache_rel = f"raw_tables/{tid}.json"
        write_json(ctx.work_dir / cache_rel, rows)
        tables_out.append(
            {
                "table_id": tid,
                "asset_id": tbl.get("file", tid),
                "path": tbl.get("file", ""),
                "name": tbl.get("label", tid),
                "encoding": "utf-8",
                "n_rows": len(rows),
                "columns": headers,
                "cache": cache_rel,
                "faults": [],
                "chemical_na_preserved": True,
                "duplicate_key_candidates": [],
                "unit_candidates": {},
            }
        )

    chunks_p = ctx.work_dir / "source_chunks.json"
    raw_chunks = common.readlines(chunks_p) if chunks_p.is_file() else []
    rule_chunks = [
        {
            "anchor": c.get("anchor", ""),
            "asset_id": c.get("file", ""),
            "role": "protocol"
            if str(c.get("file", "")).lower().endswith((".md", ".txt"))
            else "document",
            "text": c.get("text", ""),
        }
        for c in raw_chunks
        if c.get("text")
    ]
    write_json(ctx.work_dir / "rule_chunks.json", rule_chunks)

    assets = [
        {
            "asset_id": f.get("asset_id", f"A{i:03d}"),
            "path": f.get("relpath", ""),
            "role": f.get("role", "document"),
            "size": f.get("size_bytes", 0),
            "sha256": f.get("sha256", ""),
            "issues": [],
        }
        for i, f in enumerate(inv.get("files", []), 1)
    ]
    data_inv = {
        "case_id": inv.get("case_id"),
        "input": str(ctx.input_dir),
        "output": str(ctx.output_dir),
        "case_path": str(ctx.case_path.relative_to(ctx.input_dir)) if ctx.case_path.is_file() else "",
        "assets": assets,
        "tables": tables_out,
        "schema_alignment_candidates": [],
        "faults": list(inv.get("limits", [])) + list(inv.get("issues", [])),
        "blocking_issues": [],
    }
    write_json(ctx.work_dir / "data_inventory.json", data_inv)
    return data_inv


def s13_plan_schema_fn(ctx: PipelineContext) -> dict[str, Any]:
    return common.schema("edit_and_build_plan")


def s13_payload_schema_fn(ctx: PipelineContext) -> dict[str, Any]:
    return common.schema("tex_audit_payload")


def s13_plan_prefill_fn(ctx: PipelineContext) -> dict[str, Any]:
    ns = SimpleNamespace(
        work=ctx.work_dir,
        src=ctx.work_dir / "edited_src",
        input=ctx.input_dir,
        output=ctx.output_dir,
        case=ctx.case_path,
        task=ctx.task_path,
        emit_skeleton=True,
        scaffold_draft=True,
    )
    tex_project_inventory.emit_skeleton(ns)
    inv = common.load(ctx.work_dir / "tex_inventory.json")
    src = ctx.work_dir / "edited_src"
    cls, engine, backend, subfiles, bib_files, packages = _infer_engine_and_bib(inv, src)
    tpl = common.obj(common.RULES["templates"].get(cls.removesuffix(".cls")))
    plan_bindings, _ = _find_auto_bindings(ctx.work_dir, src, inv, limit=3)

    return {
        "target_engine": engine,
        "bib_backend": backend,
        "template_cls": cls,
        "main_tex": inv["main_tex"],
        "subfiles": subfiles,
        "bib_files": bib_files,
        "package_plan": [{"name": n, "action": "keep"} for n in packages],
        "template_required_fields": common.arr(tpl.get("required")),
        "source_fact_bindings": plan_bindings,
        "edit_tasks": [f"Audit structure, citations, provenance, and build of {inv['main_tex']} ({inv['authoring_mode']})."],
        "human_confirmation_policy": "Unverified values, missing bib fields, and layout require human confirmation.",
    }


def s13_plan_validate_fn(ctx: PipelineContext, plan: dict[str, Any], acc: ErrorAccumulator) -> dict[str, Any]:
    schema = common.schema("edit_and_build_plan")
    schema_errs = validate_against_contract(plan, schema, root_schema=schema, return_details=True)
    if schema_errs:
        acc.extend_from_schema_errors(schema_errs)
    ph_hits = common.placeholder_scan(plan)
    if ph_hits:
        acc.add("PLACEHOLDER_IN_PLAN", f"Plan contains placeholder tokens: {ph_hits[:5]}", path="$.plan", fix_hint="Replace all <<FILL:...>> / TODO markers with grounded values.")
    src = ctx.work_dir / "edited_src"
    main = common.string(plan.get("main_tex"))
    try:
        main_p = common.safe(src, main)
        if not main.endswith(".tex") or not main_p.is_file():
            acc.add("MISSING_MAIN_TEX", f"main_tex missing: {main}", path="$.main_tex", fix_hint="Set main_tex to an existing .tex file.")
    except ValueError as exc:
        acc.add("UNSAFE_MAIN_TEX", str(exc), path="$.main_tex", fix_hint="Keep main_tex relative inside edited_src.")
    for idx, k in enumerate(common.arr(plan.get("subfiles")) + common.arr(plan.get("bib_files"))):
        try:
            if not common.string(k) or not common.safe(src, k).is_file():
                acc.add("MISSING_PLANNED_FILE", f"Planned file missing: {k}", path=f"$.files[{idx}]", fix_hint="Remove missing file or restore it in edited_src.")
        except ValueError as exc:
            acc.add("UNSAFE_PLANNED_FILE", str(exc), path=f"$.files[{idx}]")

    if not acc.has_errors:
        write_json(ctx.work_dir / "edit_and_build_plan.json", plan)
        write_json(ctx.work_dir / "plan_locked.json", plan)
    return {"plan_valid": not acc.has_errors}


def s13_execute_fn(
    ctx: PipelineContext,
    plan: dict[str, Any],
    acc: ErrorAccumulator,
    *,
    resume_from: str | None = None,
    stdlib_only: bool = False,
) -> dict[str, Any]:
    w = ctx.work_dir
    src = w / "edited_src"
    write_json(w / "edit_and_build_plan.json", plan)
    main = common.string(plan.get("main_tex"))
    tex_structure_and_bib_auditor.stage_figures(w, src, main)
    static = tex_structure_and_bib_auditor.audit(w, plan)
    write_json(w / "static_audit_report.json", static)
    common.trace(w, "tex_static_audit", sha256=common.hashfile(w / "static_audit_report.json"))
    write_json(w / "frozen_edit_plan.json", plan)
    write_json(w / "tex_plan_lock.json", common.locks(w))

    ns = SimpleNamespace(
        work=w,
        src=src,
        input=ctx.input_dir,
        output=ctx.output_dir,
        case=ctx.case_path,
        task=ctx.task_path,
        plan=w / "edit_and_build_plan.json",
        stdlib_only=stdlib_only,
        tex_bin_dir=None,
        timeout=45,
        rollback_verify=False,
    )
    try:
        tex_compiler_runner.compile_project(ns, w, src)
    except OSError as exc:
        tex_compiler_runner.degraded_build(w, exc)

    build = common.load(w / "build_result.json")
    exec_res = {
        "compile_status": build.get("compile_status"),
        "tex_passes": build.get("tex_passes", 0),
        "errors_count": build.get("errors_count", 0),
        "static_blocking_count": len(static.get("blocking_issues", [])),
        "converged": build.get("converged", False),
        "stdlib_only": stdlib_only,
        "resumed_from": resume_from,
    }
    write_json(w / "execution_results.json", exec_res)
    return exec_res


def _auto_build_payload(ctx: PipelineContext) -> dict[str, Any]:
    w = ctx.work_dir
    src = w / "edited_src"
    inv = common.load(w / "tex_inventory.json")
    static = common.load(w / "static_audit_report.json")
    build = common.load(w / "build_result.json")
    plan = common.load(w / "frozen_edit_plan.json")
    ev = source_fact_reconciler.evidence(w)
    tex_keys = sorted(k for k in common.tree(src) if k.endswith(".tex"))
    main = inv.get("main_tex") or (tex_keys[0] if tex_keys else "main.tex")

    _, auto_bindings = _find_auto_bindings(w, src, inv, limit=4)
    # Fulfill any plan bindings if not already in auto_bindings
    bound_anchors = {b["source_anchor"] for b in auto_bindings}
    for pb in common.arr(plan.get("source_fact_bindings")):
        a = common.string(common.obj(pb).get("source_anchor"))
        q = common.string(common.obj(pb).get("quote"))
        loc = common.string(common.obj(pb).get("tex_location"))
        if a and a not in bound_anchors and loc and re.fullmatch(r".+\.tex:\d+", loc):
            auto_bindings.append(
                {
                    "item_type": "text",
                    "source_anchor": a,
                    "quote": q,
                    "tex_location": loc,
                    "tex_value_or_citation": q,
                }
            )
            bound_anchors.add(a)

    # Collect diff changes honestly without unverified numbers
    patch_txt = source_fact_reconciler.diff(w)
    changed_files = sorted(
        {m.group(1) for m in re.finditer(r"(?m)^\+\+\+ b/(.+)$", patch_txt)}
    )
    resolved_fixes = [f"Edited {f} in working source copy." for f in changed_files]

    # Collect unresolved exceptions honestly
    unresolved: list[str] = []
    for iss in common.arr(static.get("blocking_issues")):
        unresolved.append(f"static:{iss.get('category')}:{iss.get('file')}:{iss.get('detail')}")
    for miss in common.arr(build.get("missing_or_conflicting_materials")):
        unresolved.append(f"build:{miss}")
    for lim in common.arr(inv.get("limits")):
        unresolved.append(f"input:{lim}")
    if inv.get("authoring_mode") == "from_source_draft" and not auto_bindings:
        unresolved.append("from_source_draft: no source-to-TeX bindings yet authored")

    # Collect human confirmation items (including missing_bib_field required by reconciler)
    human_items: list[str] = []
    for iss in common.arr(static.get("issues")):
        if iss.get("category") == "missing_bib_field":
            human_items.append(f"{iss.get('detail')}: missing BibTeX field requires verification.")
    for adv in common.arr(build.get("advisory_issues")):
        if str(adv).startswith("Warning--empty"):
            human_items.append(str(adv))
    if not human_items:
        human_items.append("Author visual layout and semantic review required before final submission.")

    # Preserve limitation statements from scientific chunks
    uncertainties: list[str] = []
    for anchor, line in ev.items():
        fname = anchor.rsplit(":p", 1)[0]
        if fname.endswith((".bib", ".cls", ".sty", ".bst")):
            continue
        if source_fact_reconciler.LIMIT_HEADING.match(line) or source_fact_reconciler.LIMIT_STATEMENT.search(line):
            uncertainties.append(line.strip()[:240])
    uncertainties.append(
        f"Compilation state is {build.get('compile_status')}; results reflect audited sources and require visual review."
    )
    uncertainties = common.unique(uncertainties)

    # Choose real anchors for claims
    non_bib_anchors = sorted(
        (a for a in ev if not a.rsplit(":p", 1)[0].endswith((".bib", ".cls", ".sty", ".bst"))),
        key=lambda a: (1 if a.rsplit(":p", 1)[0].endswith(".tex") else 0, a),
    )
    fallback_anchor = f"{main}:1"
    claim_anchor = non_bib_anchors[0] if non_bib_anchors else fallback_anchor
    prov_anchor = auto_bindings[0]["source_anchor"] if auto_bindings else claim_anchor

    c_status = build.get("compile_status")
    comp_text = (
        "Multi-pass TeX compilation converged cleanly and produced verifiable build outputs."
        if c_status == "compiled_converged"
        else f"Compilation halted or skipped with status {c_status}; honest diagnostics and editable sources retained."
    )
    claims = [
        {
            "id": "C01",
            "category": "structure_and_packages",
            "text": f"Audited manuscript structure and package ordering for class {plan.get('template_cls')}.",
            "anchors": [claim_anchor],
        },
        {
            "id": "C02",
            "category": "math_and_tables",
            "text": "Inspected mathematical environments and tabular structures against static rules without inventing values.",
            "anchors": [claim_anchor],
        },
        {
            "id": "C03",
            "category": "citations_and_refs",
            "text": "Audited cross-references and bibliography entries while keeping bibliography files separate from body evidence.",
            "anchors": [claim_anchor],
        },
        {
            "id": "C04",
            "category": "compilation_and_repro",
            "text": comp_text,
            "anchors": [claim_anchor],
        },
        {
            "id": "C05",
            "category": "source_provenance",
            "text": "Reconciled provenance bindings against immutable raw snapshots and source anchors.",
            "anchors": [prov_anchor],
        },
        {
            "id": "C06",
            "category": "limitations_and_human_checks",
            "text": "Retained explicit limitations, missing materials, and human confirmation items without overclaiming.",
            "anchors": [claim_anchor],
        },
    ]

    return {
        "provenance_bindings": auto_bindings,
        "resolved_fixes": resolved_fixes,
        "unresolved_exceptions": common.unique(unresolved),
        "human_confirmation_items": common.unique(human_items),
        "claims": claims,
        "uncertainty": uncertainties,
        "contract_values": {},
    }


def _is_empty_skeleton_payload(payload: dict[str, Any]) -> bool:
    claims = common.arr(payload.get("claims"))
    has_only_pending = bool(claims) and all(
        isinstance(c, dict) and str(c.get("id", "")).lower() in ("", "pending")
        for c in claims
    )
    return (
        not common.arr(payload.get("provenance_bindings"))
        and not common.arr(payload.get("resolved_fixes"))
        and (not claims or has_only_pending)
    )


def s13_reconcile_fn(ctx: PipelineContext, payload: dict[str, Any], acc: ErrorAccumulator) -> dict[str, Any]:
    w = ctx.work_dir
    use_payload = payload
    custom_p = w / "tex_audit_payload.json"
    if _is_empty_skeleton_payload(payload):
        if custom_p.is_file() and not _is_empty_skeleton_payload(common.load(custom_p)):
            use_payload = common.load(custom_p)
        else:
            use_payload = _auto_build_payload(ctx)

    write_json(custom_p, use_payload)
    plan = common.load(w / "frozen_edit_plan.json")
    static = tex_structure_and_bib_auditor.audit(w, plan)
    build = common.load(w / "build_result.json")
    draft = common.textfile(w / "draft.md") if (w / "draft.md").is_file() else ""

    r = source_fact_reconciler.reconcile(w, use_payload, static, build, draft)
    if common.locks(w) != common.load(w / "tex_plan_lock.json"):
        r["blocking_issues"].append("lock drift")

    common.write(w / "reconciled_provenance.json", r)
    common.write(w / "changelog.json", r["changes"])
    common.write(w / "manuscript_diff.patch", source_fact_reconciler.diff(w))
    common.write(w / "fact_provenance_table.csv", common.csv_text(r["rows"], source_fact_reconciler.FACT))
    common.write(
        w / "verified_tex_snippet.md",
        "\n".join(
            f"{v['tex_location']} {v['tex_value_or_citation']}"
            for v in r["rows"]
            if not v["requires_human_confirmation"] and not r["blocking_issues"]
        ),
    )
    common.trace(w, "tex_reconcile", sha256=common.hashfile(w / "reconciled_provenance.json"))
    tex_compiler_runner.rollback(w)

    if r["blocking_issues"]:
        for idx, issue in enumerate(r["blocking_issues"]):
            acc.add("RECONCILE_BLOCKED", str(issue), path=f"$.reconcile[{idx}]", fix_hint="Inspect $W/reconciled_provenance.json and fix bindings/claims.")

    write_json(
        w / "reconciled_metrics.json",
        {"rows": len(r["rows"]), "claims": len(r["claims"]), "blocking_issues": r["blocking_issues"]},
    )
    return {"bindings": len(r["rows"]), "claims": len(r["claims"]), "blocking_issues": len(r["blocking_issues"])}


def s13_compile_fn(ctx: PipelineContext, acc: ErrorAccumulator) -> dict[str, Any]:
    w = ctx.work_dir
    o = ctx.output_dir
    src = w / "edited_src"
    plan = common.locked(w)
    case_obj = common.load(ctx.case_path)
    notes: list[str] = []
    contract = common.discover_output_contract(case_obj, notes)
    inv, st, b, r, payload = [
        common.load(w / (k + ".json"))
        for k in (
            "tex_inventory",
            "static_audit_report",
            "build_result",
            "reconciled_provenance",
            "tex_audit_payload",
        )
    ]
    notes.extend(b.get("advisory_issues", []))
    extra = common.obj(payload.get("contract_values"))
    draft = common.textfile(w / "draft.md") if (w / "draft.md").is_file() else ""
    draft = "\n".join(s for s in draft.splitlines() if not re.match(r"^\[C\d+\]", s))

    missing = inv["limits"] + b["missing_or_conflicting_materials"] + common.arr(payload.get("unresolved_exceptions"))
    limits = (
        common.aslist(payload.get("uncertainty"))
        + missing
        + inv["advisory_issues"]
        + notes
        + ["版面和语义仍需作者复核。"]
    )
    base = dict(
        case_id=case_obj["case_id"],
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
        editable_source_files=["manuscript_src/" + k for k in common.tree(src)],
        human_confirmation_items=r["human_confirmation_items"],
        missing_or_conflicting_materials=missing,
        claims=r["claims"],
        sources=inv["files"],
        uncertainty=limits,
        change_records=r["changes"],
        diff="manuscript_diff.patch",
    )
    result = contract_compiler.project(contract, base, extra)
    report = contract_compiler.render(inv, st, b, r, plan, draft, limits)
    candidate = dict(
        result=result,
        base=base,
        report=report,
        extra=extra,
        draft=draft,
        hashes=contract_compiler.fingerprints(w),
        advisory_issues=notes,
    )
    common.write(w / "candidate.json", candidate)
    bounded, compacted = sync_bounded_result(o, result, result, contract)
    common.write(o / "report.md", report)
    common.write(o / "final_reply_brief.md", contract_compiler.brief("partial", b, r, o))
    common.write(o / "tex_diagnostics_matrix.csv", contract_compiler.matrix(st, b, r["changes"]))
    common.write(o / "fact_and_citation_audit.csv", (w / "fact_provenance_table.csv").read_bytes())
    common.replicate(src, o / "manuscript_src")
    for k in contract_compiler.ART:
        common.write(o / k, (w / k).read_bytes())
    preview = o / "compiled_preview"
    if preview.exists() and not preview.is_symlink():
        common.shutil.rmtree(preview)
    if b["compile_status"] == "compiled_converged":
        for k in b["preview"]:
            common.write(common.safe(o, "compiled_preview/" + Path(k).name), common.safe(w / "tex_build", k).read_bytes())
    common.trace(w, "tex_contract", candidate_sha256=common.hashfile(w / "candidate.json"), hashes=candidate["hashes"])
    trace_src = w / ("stage_trace.json" if (w / "stage_trace.json").is_file() else "tool_trace.jsonl")
    common.write(o / "tool_trace.json", common.readlines(trace_src))
    return {
        "result_bytes": (o / "result.json").stat().st_size,
        "compacted": compacted,
        "full_index_written": (o / "_index/result_full.json").is_file(),
    }


def s13_audit_fn(ctx: PipelineContext, acc: ErrorAccumulator) -> dict[str, Any]:
    w = ctx.work_dir
    o = ctx.output_dir
    ns = SimpleNamespace(
        work=w,
        src=w / "edited_src",
        input=ctx.input_dir,
        output=o,
        case=ctx.case_path,
        task=ctx.task_path,
    )
    rc = consistency_auditor.examine(ns, w, w / "edited_src", o)
    gate = common.load(w / "gate_report.json")
    write_json(o / "gate_report.json", gate)

    case_obj = common.load(ctx.case_path)
    schema = common.discover_output_contract(case_obj)
    pub = read_json(o / "result.json")
    card_a_errs = validate_against_contract(pub, schema, root_schema=schema, return_details=True)
    if card_a_errs:
        acc.extend_from_schema_errors(card_a_errs)
    res_bytes = (o / "result.json").stat().st_size
    acc.check(res_bytes <= MAX_RESULT_BYTES, "RESULT_OVER_72KB", f"result.json exceeds 72,000 B ({res_bytes})", path="$.result")

    brief_txt = (o / "final_reply_brief.md").read_text("utf-8") if (o / "final_reply_brief.md").is_file() else ""
    acc.check(
        bool(brief_txt.strip()) and len(brief_txt) <= BRIEF_MAX_CHARS and estimate_tokens(brief_txt) <= BRIEF_MAX_TOKENS,
        "BRIEF_BUDGET",
        f"final_reply_brief.md invalid or exceeds budget ({estimate_tokens(brief_txt)} tokens)",
        path="$.brief",
    )

    if rc != 0:
        for i, msg in enumerate(gate.get("blocking_issues", [])):
            acc.add("GATE_FAILED", str(msg), path=f"$.gates[{i}]", fix_hint="Inspect $W/gate_report.json.")

    return {
        "status": gate.get("status"),
        "result_bytes": res_bytes,
        "brief_tokens": estimate_tokens(brief_txt),
        "blocking_issues": len(gate.get("blocking_issues", [])),
    }


ADAPTER = PipelineAdapter(
    name="latex-authoring-and-compilation",
    skill_dir=SCRIPTS_DIR.parent,
    entry_script="scripts/skill_runner.py",
    inventory_fn=s13_inventory_fn,
    plan_schema_fn=s13_plan_schema_fn,
    payload_schema_fn=s13_payload_schema_fn,
    plan_prefill_fn=s13_plan_prefill_fn,
    plan_validate_fn=s13_plan_validate_fn,
    execute_fn=s13_execute_fn,
    reconcile_fn=s13_reconcile_fn,
    compile_fn=s13_compile_fn,
    audit_fn=s13_audit_fn,
)


def main(argv: list[str] | None = None) -> int:
    raw_argv = list(sys.argv[1:] if argv is None else argv)
    # Delegate legacy S13 inspect flags (--sources/--tree/--toolchain/--file/--bib/--log) cleanly
    if raw_argv and raw_argv[0] == "inspect" and any(
        f in raw_argv for f in ("--sources", "--tree", "--toolchain", "--file", "--bib", "--log", "--labels", "--cites", "--macros")
    ):
        sys.argv = [str(SCRIPTS_DIR / "inspect_tex_source.py"), *raw_argv[1:]]
        inspect_tex_source.main()
        return 0

    # Support --stdlib-only propagation across run-auto inventory + execute
    if "--stdlib-only" in raw_argv:
        os.environ["S13_STDLIB_ONLY"] = "1"
    else:
        os.environ.pop("S13_STDLIB_ONLY", None)

    # Support S13 domain filenames (edit_and_build_plan.json / tex_audit_payload.json) in run-auto
    if raw_argv and raw_argv[0] == "run-auto":
        if "--work" in raw_argv:
            w_idx = raw_argv.index("--work") + 1
            if w_idx < len(raw_argv):
                w_dir = Path(raw_argv[w_idx])
                if "--plan" not in raw_argv and not (w_dir / "plan.json").is_file() and (w_dir / "edit_and_build_plan.json").is_file():
                    raw_argv.extend(["--plan", str(w_dir / "edit_and_build_plan.json")])
                if "--payload" not in raw_argv and not (w_dir / "payload.json").is_file() and (w_dir / "tex_audit_payload.json").is_file():
                    raw_argv.extend(["--payload", str(w_dir / "tex_audit_payload.json")])

    return run_cli(ADAPTER, raw_argv)


if __name__ == "__main__":
    raise SystemExit(main())
