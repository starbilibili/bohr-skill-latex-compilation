"""Package hygiene and synthetic regression probes. All scratch files live in a temporary directory."""

from common import *
import py_compile, stat
from unittest.mock import patch
from tex_compiler_runner import parse_tex_log_and_blg, warning_bibtex
from tex_structure_and_bib_auditor import audit

sys.path.insert(0, str(ROOT / "examples"))
from run_minimal_demo import replay, step, EX


def require(flag, label):
    if not flag:
        raise ValueError(label)


def package(root, strict=False):
    url = root / "GITHUB_URL.txt"
    files = [f for f in root.rglob("*") if f.is_file()]
    require(len(files) <= 50 and len(files) >= 43 + int(url.is_file()), "file count")
    require(sum(f.stat().st_size for f in files) <= 2000000, "size")
    with tempfile.TemporaryDirectory(dir="/tmp") as tmp:
        for f in [root, *root.rglob("*")]:
            require(
                not f.is_symlink() and f.name not in (".git", ".DS_Store", "__pycache__"),
                "nonportable " + f.name,
            )
            require(stat.S_IMODE(f.stat().st_mode) == (0o755 if f.is_dir() else 0o644), "mode " + f.name)
            if f.is_dir():
                continue
            require(
                f.suffix in (".yaml", ".yml", ".md", ".tex", ".bib", ".py", ".csv", ".txt", ".json")
                or f.name == "LICENSE",
                "extension",
            )
            s = f.read_bytes().decode("utf8")
            require(
                f.stat().st_size <= 500000
                and "\x00" not in s
                and not any(k in s for k in ("/Us" + "ers/", "/ho" + "me/", "C:" + chr(92))),
                "portability " + f.name,
            )
            require(
                not re.search(
                    r'(?i)sk-[a-z\d_-]{20,}|gh[pousr]_[a-z\d]{20,}|(?:api[_-]?key|token|password)\s*[:=]\s*["\x27]?[a-z\d_\-]{12,}|BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY|[\w.+-]+@[\w-]+\.[a-z]{2,}',
                    s,
                ),
                "credential " + f.name,
            )
            if f.suffix == ".py":
                py_compile.compile(str(f), cfile=str(Path(tmp).resolve() / "bytecode"), doraise=True)
            if f.suffix in (".yaml", ".yml", ".json"):
                json.loads(s)
            if f.name == "SKILL.md":
                require(
                    150 <= len(s.splitlines()) <= 170
                    and len(s.encode("utf-8")) <= 6800
                    and estimate_tokens(s) < 3000
                    and s.startswith("---\nname: latex-authoring-and-compilation\ndescription:")
                    and "Use when" in s
                    and "Do not use when" in s
                    and "run-auto" in s
                    and not any(k in s for k in ("16384", "set -e", "\ncat ", "\ncd ")),
                    "skill budget",
                )
                boot = 'export S="${S:-${SKILL_DIR:-/skills/weekly-skill}}" I="${I:-/input}" W="${W:-/app/work}" O="${O:-/app/output}"\n'
                blocks = re.findall(r"(?:~~~|```)sh\n(.*?)(?:~~~|```)", s, re.S)
                require(blocks and all(b.startswith(boot) for b in blocks), "stateless shell blocks")
            if f.name == "SUBMISSION.md":
                require(
                    55 <= len(s.splitlines()) <= 68
                    and re.findall("(?m)^## (.+)$", s) == ["好任务", "好作品", "好效果"]
                    and "local_tests" not in s
                    and not re.search(r"\b[0-9a-f]{64}\b", s)
                    and "ILLUSTRATIVE_SYNTHETIC_EXAMPLE_ONLY" in s,
                    "submission structure",
                )
            if f.name.startswith("expected_"):
                if f.suffix == ".json":
                    require('"_example_notice": "ILLUSTRATIVE_SYNTHETIC_EXAMPLE_ONLY"' in s, "example")
                else:
                    require(
                        "ILLUSTRATIVE_SYNTHETIC_EXAMPLE_ONLY" in s and len(s.splitlines()) >= 30,
                        "example excerpt",
                    )
    if strict or url.is_file():
        require(url.is_file(), "missing GitHub URL")
        parts = textfile(url).splitlines()
        require(
            len(parts) == 1
            and re.fullmatch(r"https://github\.com/[a-zA-Z0-9-]+/[\w.-]+/?", parts[0].strip()),
            "invalid GitHub URL",
        )
    return len(files)


def mock_tools(root, mode="ok"):
    d = root / "bin"
    ensure_dir(d)
    code = r"""import sys
from pathlib import Path
if '--version' in sys.argv:
 print('synthetic test engine');sys.exit()
job=Path(sys.argv[-1]).stem
def emit(ext,text):Path(job+'.'+ext).write_text(text)
if Path(sys.argv[0]).name in ('bibtex','biber'):
 emit('bbl','reference')
 emit('blg','Warning--empty year in pending' if mode=='cascade' else 'ok')
 sys.exit()
counter=Path('count')
n=int(counter.read_text())+1 if counter.exists() else 1
counter.write_text(str(n))
emit('aux','\\citation{guide}\n\\bibdata{refs}')
emit('toc',str(min(n,2)))
emit('pdf','%PDF-1.4\n% synthetic shim, no rendered pages\n%%EOF')
if mode=='cascade' and n>1:
 emit('log', '''draft_broken.tex:3: File 'booktabs.sty' not found
draft_broken.tex:7: Undefined control sequence \\toprule
draft_broken.tex:8: Undefined control sequence \\midrule
Overfull \\hbox (18.5pt too wide) at lines 9--10''')
 sys.exit(1)
if mode=='font0':
 emit('log','draft_broken.tex:3: font syntheticfont not found')
 sys.exit()
emit('log','Rerun to get cross-references right' if n<{'late':5,'unstable':6}.get(mode,2) else 'Package: booktabs 2024/01/01 v1')
"""
    for name in ("pdflatex", "bibtex", "biber"):
        f = d / name
        write(f, "#!" + sys.executable + " -B\nmode=" + repr(mode) + "\n" + code)
        f.chmod(0o755)
    return d


def make_pdf(path, content, binary=False, locked=False, scan=False):
    stream = b"BT 1 0 0 1 10 20 Tm (" + content + b") Tj ET"
    if binary:
        stream = zlib.compress(stream)
    raw = base64.a85encode(stream) + b"~>"
    data = (
        b"%PDF-1.4\n1 0 obj << /Type /Page /Contents 2 0 R >> endobj\n2 0 obj << /Filter [/ASCII85Decode "
        + (b"/FlateDecode" if binary else b"")
        + b"] >> stream\n"
        + raw
        + b"\nendstream\nendobj\n"
    )
    if locked:
        data += b"/Encrypt 3 0 R\n"
    if scan:
        data = data.split(b"2 0 obj")[0] + b"/Subtype /Image\n"
    write(path, data + b"%%EOF" + b" " * 1500)


def formats(tmp):
    p = tmp / "sample.pdf"
    phrase = b"Long searchable experimental result (cid:12)"
    for compressed in (True, False):
        make_pdf(p, phrase, compressed)
        a = extract_pdf(p, True)
        require("partial_glyph_loss" in a["issues"] and a["extractor"] == "stdlib", "ASCII85 fallback")
    make_pdf(p, phrase, locked=True)
    require(not extract_pdf(p, True)["pages"], "locked fallback")
    with patch(
        "common.subprocess.run",
        side_effect=[subprocess.CompletedProcess([], 0, phrase + b"x" * i) for i in range(5)],
    ):
        a = extract_pdf(p)
        require(
            a["extractor"] == "pdfplumber"
            and "partial_glyph_loss" in a["issues"]
            and len(a["attempts"]) == 5,
            "empty password candidate",
        )
    make_pdf(p, b"", scan=True)
    require(extract_pdf(p, True)["status"] == "unextractable_scan_layer", "scan")
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr(
            "xl/styles.xml",
            '<styleSheet><numFmts><numFmt numFmtId="170" formatCode="[Red]0.0"/></numFmts><cellXfs><xf numFmtId="170"/><xf numFmtId="14"/></cellXfs></styleSheet>',
        )
        z.writestr(
            "xl/worksheets/sheet1.xml",
            '<worksheet><row><c><v>45</v></c><c s="1" t="str"><v>10</v></c><c t="e" s="1"><v>#N/A</v></c><c t="s"><v/></c><c s="1"><v>2</v></c></row></worksheet>',
        )
    write(tmp / "table.xlsx", buf.getvalue())
    require(next(xlsx(tmp / "table.xlsx"))[1][0] == ["45", "10", "#N/A", "", "1900-01-01"], "xlsx")
    require(
        not missing("Na") and missing("NA") and decode_text("钠元素".encode("gb18030"))[0] == "钠元素",
        "encoding",
    )
    require(
        BODY_HEADING.match("3.1 Results — profile")
        and not leaves_references("2. Methods 2021", "2. Methods 2021"),
        "reference guard",
    )


def probes(tmp):
    inp = tmp / "input"
    replicate(EX / "minimal_case", inp)
    write(inp / "trial.cls", "\\LoadClass{article}")
    write(inp / "probe.sty", "\\ProvidesPackage{probe}")
    lockedfile = inp / "closed.txt"
    write(lockedfile, "not accessible")
    lockedfile.chmod(0)
    try:
        link = tmp / "link"
        link.symlink_to(tmp / "mock", target_is_directory=True)
        d = mock_tools(tmp)
        r = replay(link.resolve(), False, d, source=inp)
        w = link / "work"
        inv = load(w / "tex_inventory.json")
        summary = textfile(link / "output/final_reply_brief.md")
        require(0 < len(summary) <= 1500 and estimate_tokens(summary) <= 400, "brief budget")
        require(r["status"] == "partial" and "inaccessible:closed.txt" in inv["limits"], "permission")
        require(
            len(inv["tables"]) == 1 and not any("empty_table" in s for s in inv["limits"]),
            "control isolation",
        )
        rows = readlines(w / ("source_chunks.json" if (w / "source_chunks.json").is_file() else "source_chunks.jsonl"))
        require(
            any(x["code"] and "cleveref" in x["text"] for x in rows)
            and any(x["reference"] and "1999" in x["text"] for x in rows)
            and not any(x["reference"] and "Appendix" in x["text"] for x in rows),
            "fences/references",
        )
        custom = w / "edited_src/draft_broken.tex"
        before = custom.read_bytes()
        try:
            write(custom, before.replace(b"{article}", b"{trial}"))
            plan = load(w / "frozen_edit_plan.json")
            plan["template_cls"] = "trial"
            require(not audit(w.resolve(), plan)["blocking_issues"], "custom class")
        finally:
            write(custom, before)
        require(
            all((w / "edited_src" / k).is_file() for k in ("trial.cls", "probe.sty")), "local templates"
        )
        step("tex_compiler_runner", "--work", w, "--rollback-verify")
        require(load(w / "rollback_verification.json")["verified"], "rollback")
        require(load(w / "build_result.json")["tex_passes"] == 3, "pass count")
        mock_tools(tmp, "cascade")
        step("tex_compiler_runner", "--work", w, "--tex-bin-dir", d)
        issues = load(w / "build_result.json")["diagnostics"]
        require(
            sum(bool(v["cascade_root_cause_id"]) for v in issues) == 2 and len(issues) == 5, "cascade"
        )
        mock_tools(tmp, "font0")
        step("tex_compiler_runner", "--work", w, "--tex-bin-dir", d)
        b = load(w / "build_result.json")
        require(
            b["compile_status"] == "compiled_failed_missing_dependency"
            and b["missing_or_conflicting_materials"],
            "rc0 font degradation",
        )
    finally:
        lockedfile.chmod(0o644)


def v2_probes(tmp):
    inp = tmp / "v2input"
    replicate(EX / "minimal_case", inp)
    w, o = tmp / "v2work", tmp / "v2output"
    case = ["--work", w, "--output", o, "--case", inp / "case.json"]
    step("tex_project_inventory", *case, "--input", inp, "--bootstrap", "--stdlib-only")
    contract = discover_output_contract(load(inp / "case.json"))
    result = load(o / "result.json")
    require(
        result["status"] == "partial" and not validate_against_contract(result, contract),
        "bootstrap fallback",
    )
    require(
        (w / "partial_diagnostics.json").is_file() and (o / "final_reply_brief.md").is_file(),
        "bootstrap artifacts",
    )
    write(o / "result.json", {**result, "claims": [{"id": "C01"}]})
    keep = hashfile(o / "result.json")
    step("tex_project_inventory", *case, "--input", inp, "--bootstrap", "--stdlib-only")
    require(hashfile(o / "result.json") == keep, "bootstrap no-clobber")
    step(
        "tex_project_inventory",
        *case,
        "--input",
        inp,
        "--stdlib-only",
        "--emit-skeleton",
        "--scaffold-draft",
    )
    plan = load(w / "edit_and_build_plan_skeleton.json")
    require(
        plan["main_tex"] == "draft_broken.tex"
        and plan["bib_backend"] == "bibtex"
        and plan["source_fact_bindings"]
        and all("<<FILL:" in str(v) for v in plan["edit_tasks"]),
        "skeleton prefill",
    )
    payload = load(w / "tex_audit_payload_skeleton.json")
    require(
        len(payload["claims"]) == 6
        and (w / "draft_skeleton.md").is_file()
        and all(c["anchors"] for c in payload["claims"]),
        "payload skeleton",
    )
    require(
        validate_against_contract(
            {"x": 1}, {"$defs": {"no": False}, "properties": {"x": {"$ref": "#/$defs/no"}}}
        )
        and not validate_against_contract(
            {"x": 1}, {"$defs": {"yes": True}, "properties": {"x": {"$ref": "#/$defs/yes"}}}
        ),
        "boolean ref",
    )
    require(
        not validate_against_contract(
            {"s": "ok"}, {"properties": {"s": {"type": "string", "minLength": None}}}
        )
        and validate_against_contract(
            {"s": "ok"}, {"properties": {"s": {"type": "string", "pattern": "["}}}
        ),
        "null bound and bad pattern",
    )
    require(
        placeholder_scan({"edit_tasks": ["TODO fix"]})
        and not placeholder_scan({"quote": "TODO raw", "human_confirmation_items": ["待补充"]}),
        "placeholder guard",
    )
    require(
        warning_bibtex(["biber", "main"], 1, "WARN - legacy entry\n", "\\entry{k}{}")
        and not warning_bibtex(["biber", "main"], 1, "ERROR - bad\n", "\\entry{k}{}"),
        "biber warning symmetry",
    )
    for hc in ("__init__.py", "bootstrap_skeleton.py", "bounded_io.py", "common_schema.py", "error_accumulator.py", "skill_runner.py"):
        require((ROOT / "scripts/harness_core" / hc).is_file(), "missing harness_core " + hc)
    require((ROOT / "scripts/skill_runner.py").is_file() and (ROOT / "scripts/bounded_result.py").is_file(), "missing v3 runner")


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--strict-github", action="store_true")
    p.add_argument("--stdlib-only", action="store_true")
    a = p.parse_args()
    n = package(ROOT, a.strict_github)
    with tempfile.TemporaryDirectory(dir="/tmp") as tmp:
        t = Path(tmp).resolve()
        formats(t)
        probes(t)
        v2_probes(t)
        results = [replay(t / str(x), x) for x in (a.stdlib_only, not a.stdlib_only)]
        keys = ["static", "source", "provenance"]
        require(all(results[0][k] == results[1][k] for k in keys), "mode drift")
        print(
            dump(
                dict(
                    files=n,
                    checks="package formats mock rollback replay",
                    modes=[x["compile_status"] for x in results],
                    matched=len(keys),
                    **{k: results[0][k] for k in keys}
                )
            )
        )


if __name__ == "__main__":
    cli(main)
