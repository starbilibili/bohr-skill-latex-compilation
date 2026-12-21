"""Verify independent evidence, then publish the allowed state or a rich partial."""

from contract_compiler import *
from bounded_result import MAX_RESULT_BYTES, compact_result, sync_bounded_result
from harness_core.common_schema import prune_closed as _card_a_prune
from tex_structure_and_bib_auditor import audit
from tex_project_inventory import walk
from tex_compiler_runner import warning_bibtex
from source_fact_reconciler import reconcile, diff
from decimal import InvalidOperation


def main():
    a = parser().parse_args()
    w, src = paths(a)
    o = a.output
    try:
        return examine(a, w, src, o)
    except (
        ValueError,
        TypeError,
        KeyError,
        OSError,
        IndexError,
        AttributeError,
        StopIteration,
        re.error,
        InvalidOperation,
        RecursionError,
    ) as e:
        # Preserve an existing rich checkpoint even when a stage JSON is truncated.
        errors = ["G1 unreadable stage: " + type(e).__name__ + " " + str(e)[:160]]
        try:
            contract = discover_output_contract(load(a.case))
        except Exception:
            contract = {}
        try:
            result = load(o / "result.json")
        except Exception:
            result = load(w / "candidate.json")["result"]
        write(
            w / "gate_report.json",
            dict(
                gates={str(i): errors if i == 1 else [] for i in range(1, 9)},
                blocking_issues=errors,
                status="partial",
            ),
        )
        write(o / "result.json", downgrade_result(obj(result), errors, contract))
        write(
            o / "final_reply_brief.md",
            "partial · 阶段记录无法复核。请查看 gate_report.json，保留 manuscript_src/ 与已有交付。",
        )
        print(errors[0])
        return 2


def examine(a, w, src, o):
    gates = {str(i): [] for i in range(1, 9)}
    notes = []

    def check(n, test, msg):
        if not test:
            gates[str(n)].append(msg)

    def guard(n):
        def run(fn):
            try:
                fn()
            except Exception as e:
                check(n, False, str(e)[:200])

        return run

    c = load(w / "candidate.json")
    result = c["result"]
    contract = discover_output_contract(load(a.case), notes)
    inv, st, b, r, payload, plan, mf = [
        load(w / (k + ".json"))
        for k in (
            "tex_inventory",
            "static_audit_report",
            "build_result",
            "reconciled_provenance",
            "tex_audit_payload",
            "frozen_edit_plan",
            "build_repro_manifest",
        )
    ]
    notes.extend(b.get("advisory_issues", []))
    trace_src = w / ("stage_trace.json" if (w / "stage_trace.json").is_file() else "tool_trace.jsonl")
    logged = readlines(trace_src)

    def last(tool):
        return next(v for v in reversed(logged) if v["tool"] == tool)

    done = (
        b["compile_status"] == "compiled_converged" and not c["base"]["missing_or_conflicting_materials"]
    )
    final = copy.deepcopy(result)
    status_of(final, contract, not done)
    if done and "unevaluatedProperties" in json.dumps(contract):
        cand_full = {**c["extra"], **c["base"]}
        status_of(cand_full, contract, False)
        final = _card_a_prune(cand_full, contract, contract)

    @guard(1)
    def input_check():
        check(
            1,
            c["hashes"] == fingerprints(w) == last("tex_contract")["hashes"]
            and hashfile(w / "candidate.json") == last("tex_contract")["candidate_sha256"],
            "candidate/stage drift",
        )
        for tool, file in zip(
            ["tex_inventory", "tex_static_audit", "tex_build", "tex_reconcile"],
            ["tex_inventory", "static_audit_report", "build_result", "reconciled_provenance"],
        ):
            check(1, last(tool)["sha256"] == hashfile(w / (file + ".json")), tool)
        check(
            1,
            hashfile(a.case) == inv["case_sha256"] and inv["case_id"] == load(a.case)["case_id"],
            "case",
        )
        if inv["task_sha256"]:
            check(1, hashfile(inv["task_file"]) == inv["task_sha256"], "task")
        files = {v["relpath"]: v for v in manifest(w)}
        raw = w / "snapshots/raw"
        limits = []
        check(
            1,
            inv["files"] == manifest(w) and tree(raw) == {k: v["sha256"] for k, v in files.items()},
            "snapshots",
        )
        current = dict(walk(Path(inv["input"]), inv["exclude"], limits))
        check(
            1,
            set(current) == set(files)
            and sorted(limits)
            == sorted(
                inv["limits"][i]
                for i in range(len(inv["limits"]))
                if inv["limits"][i].startswith(("inaccessible:", "unreadable:"))
            ),
            "input enumeration",
        )
        for k, f in current.items():
            check(
                1,
                hashfile(f) == files[k]["sha256"]
                and f.stat().st_mode & 0o7777 == files[k]["mode"]
                and (raw / k).stat().st_mode & 0o777 == 0o444,
                k,
            )

    @guard(2)
    def source_check():
        check(2, locked(w) == plan and not st["blocking_issues"], "static")
        check(
            2, all(Path(k).suffix.lower() in SOURCE for k in tree(o / "manuscript_src")), "build debris"
        )
        check(
            2,
            b["compile_status"]
            in (
                "compiled_converged",
                "compiled_failed_errors",
                "compiled_failed_missing_dependency",
                "skipped_stdlib_only",
                "toolchain_unavailable",
            ),
            "unresolved build",
        )

    expected_bounded_partial, _, _ = compact_result(result, contract)
    expected_bounded_final, _, _ = compact_result(final, contract)

    @guard(3)
    def contract_check():
        actual = load(o / "result.json")
        non_empty_wiped = any(
            isinstance(v, list) and v and isinstance(actual.get(k), list) and not actual.get(k)
            for k, v in result.items()
        )
        check(
            3,
            actual in (result, final, expected_bounded_partial, expected_bounded_final)
            and project(contract, c["base"], c["extra"]) == result
            and (o / "result.json").stat().st_size <= MAX_RESULT_BYTES
            and not non_empty_wiped,
            "projection",
        )
        for err in validate_against_contract(final, contract, notes):
            check(3, False, err)
        check(
            3,
            c["base"]["case_id"] == inv["case_id"]
            and ("case_id" not in final or final["case_id"] == inv["case_id"]),
            "case_id",
        )

    @guard(4)
    def fact_check():
        fresh = audit(w, plan)
        check(4, tree(src) == tree(o / "manuscript_src"), "exported source drift")
        check(4, fresh == st and not fresh["blocking_issues"], "static drift")
        fresh_r = reconcile(w, payload, fresh, b, c["draft"])
        check(4, fresh_r == r and not fresh_r["blocking_issues"], "provenance")
        check(
            4,
            not overclaim_scan(c["extra"], b["compile_status"] == "compiled_converged")
            and not verify_numbers(c["extra"], b, st, set(map(Decimal, r["allowed"]))),
            "projection claims",
        )
        check(
            4,
            mf["compile_status"] == b["compile_status"] == c["base"]["compile_status"]
            and signature(mf) == last("tex_build")["manifest_sha256"],
            "compile state",
        )
        if b["compile_status"] == "compiled_converged":

            def valid_pass(p):
                if not p["returncode"]:
                    return True
                job = Path(plan["main_tex"])
                bbl = job.with_suffix(".bbl")
                root = w / "tex_build"
                return (
                    plan["bib_backend"] in ("bibtex", "biber")
                    and p["cmd"][1:] == [job.stem]
                    and p["hashes"].get(str(bbl)) == hashfile(root / bbl)
                    and warning_bibtex(
                        p["cmd"],
                        p["returncode"],
                        textfile(root / job.with_suffix(".blg")),
                        textfile(root / bbl),
                    )
                )

            check(
                4,
                b["passes"]
                and all(
                    any(
                        t.get("tool") == "tex_compile_pass"
                        and t.get("stream") == p["stream"]
                        and t.get("cmd") == p["cmd"]
                        and t.get("returncode") == p["returncode"]
                        for t in logged
                    )
                    for p in b["passes"]
                ),
                "pass trace",
            )
            hashes = [
                {k: v for k, v in item.items() if not k.endswith(".pdf")} for item in mf["pass_hashes"]
            ]
            check(4, len(hashes) >= 3 and hashes[-1] == hashes[-2], "unstable pass hashes")
            check(
                4,
                b["converged"]
                and not b["errors_count"]
                and b["tex_passes"] >= 3
                and all(valid_pass(p) for p in b["passes"])
                and hashfile(o / "compiled_preview" / Path(plan["main_tex"]).with_suffix(".pdf").name)
                == mf["compiled_pdf_sha256"],
                "PDF evidence",
            )
        elif b["compile_status"] == "compiled_failed_errors":
            check(
                4,
                not done and b["errors_count"] > 0 and bool(b["diagnostics"]),
                "failure diagnostics",
            )
        else:
            check(4, not done and bool(b["missing_or_conflicting_materials"]), "missing dependency")
        check(4, load(o / "result.json") in (result, final, expected_bounded_partial, expected_bounded_final), "result tampering")

    @guard(5)
    def assets():
        for k in ART:
            check(5, hashfile(w / k) == hashfile(o / k), k)
        check(5, tree(src) == tree(o / "manuscript_src"), "editable source")
        check(
            5,
            (o / "tex_diagnostics_matrix.csv").read_bytes() == matrix(st, b, r["changes"]).encode(),
            "diagnostics",
        )
        check(
            5,
            (o / "fact_and_citation_audit.csv").read_bytes()
            == (w / "fact_provenance_table.csv").read_bytes()
            == csv_text(r["rows"], FACT).encode(),
            "provenance",
        )
        check(5, diff(w).encode() == (o / "manuscript_diff.patch").read_bytes(), "patch")

    @guard(6)
    def report():
        s = textfile(o / "report.md")
        check(
            6,
            not overclaim_scan(c["draft"], b["compile_status"] == "compiled_converged"),
            "report conclusion",
        )
        check(
            6,
            s == c["report"]
            and all(
                claim_line(v) in s.splitlines() and len(ANCHOR.findall(claim_line(v))) <= 12
                for v in r["claims"]
            ),
            "claim chain",
        )

    @guard(7)
    def rollback():
        exported = load(o / "tool_trace.json")
        check(
            7,
            exported
            and logged[: len(exported)] == exported
            and all(
                v["tool"]
                in ("tex_source_inspect", "tool_runner", "consistency_auditor", "tex_rollback_verify")
                for v in logged[len(exported) :]
            ),
            "trace drift",
        )
        for k in ["tex_inventory", "tex_static_audit", "tex_build", "tex_reconcile", "tex_contract"]:
            check(7, bool(last(k)) and any(v["tool"] == k for v in exported), k)
        rb = load(w / "rollback_verification.json")
        check(
            7,
            rb["verified"]
            and last("tex_rollback_verify")["verified"]
            and rb["diff_sha256"] == r["diff_sha256"] == last("tex_rollback_verify")["diff_sha256"],
            "rollback",
        )

    @guard(8)
    def boundary():
        s = textfile(o / "final_reply_brief.md")
        check(
            8,
            s in (brief("partial", b, r, o), brief("complete" if done else "partial", b, r, o))
            and 0 < len(s) <= 1500
            and estimate_tokens(s) <= 400
            and bool(c["base"]["uncertainty"]),
            "brief or limits",
        )

    errors = [f"G{k} {v}" for k, seq in gates.items() for v in seq]
    published = downgrade_result(result, errors, contract) if errors else final
    recheck = validate_against_contract(published, contract)
    for v in recheck:
        gates["3"].append("downgrade_invalid: " + v)
    if recheck:
        errors = [f"G{k} {v}" for k, seq in gates.items() for v in seq]
        published = downgrade_result(result, errors, contract)
    status = "complete" if done and not errors else "partial"
    write(
        w / "gate_report.json",
        dict(gates=gates, blocking_issues=errors, advisory_issues=notes, status=status),
    )
    sync_bounded_result(o, published, published, contract)
    write(o / "final_reply_brief.md", brief(status, b, r, o))
    trace(w, "consistency_auditor", status=status, blocking_issues=errors)
    if not gates["7"]:
        trace_src2 = w / ("stage_trace.json" if (w / "stage_trace.json").is_file() else "tool_trace.jsonl")
        write(o / "tool_trace.json", readlines(trace_src2))
    print(status, str(errors)[:440])
    return 2 if errors else 0


if __name__ == "__main__":
    cli(main)
