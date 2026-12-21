"""Run TeX in a fresh project copy, retain every pass and inspect the last log."""

from common import *
from tool_runner import run
from tex_project_inventory import probe_tex_toolchain

RERUN = re.compile(
    r"Rerun to get|Label\(s\) may have changed|Rerun LaTeX|Please (?:\(re\)|re)?run (?:Biber|BibTeX)|rerunfilecheck Warning: File",
    re.I,
)


BIB_FATAL = (
    r"(^!|^error|fatal|error message|---line |couldn't open|can't open|I found no |"
    r"didn't find a database entry|undefined (citation|reference)|(citation|reference).*undefined|"
    r"repeated entry|illegal,|emergency stop|WARN - .*(?:didn't find a database entry|duplicate entry))"
)
# POSIX ERE shared by Python and the standalone build script after flattening lines.
BBL_PATTERN = (
    r"\\begin\{thebibliography\}.*\\bibitem[ \t]*(\[[^]]*\])?[ \t]*"
    r"\{[^{}]+\}.*\\end\{thebibliography\}"
).replace(r"\t", "\t")


def warning_bibtex(cmd, rc, blg, bbl):
    name = Path(cmd[0]).name
    if rc != 1:
        return False
    if name in ("bibtex", "bibtexu"):
        if not re.search(r"(?m)^Warning--", blg):
            return False
        if any(v["severity"] == "blocking" for v in parse_tex_log_and_blg("", blg)):
            return False
        return bool(re.search(BBL_PATTERN, bbl.replace("\n", " ")))
    if name == "biber":
        if re.search(r"(?m)^(?:ERROR|FATAL) - ", blg) or not re.search(r"(?m)^WARN - ", blg):
            return False
        if any(v["severity"] == "blocking" for v in parse_tex_log_and_blg("", blg)):
            return False
        return bool(bbl.strip())
    return False


def recipe_line(cmd):
    line = shlex.join(cmd)
    if cmd[0] == "biber":
        job = shlex.quote("./" + cmd[1])
        return "\n".join(
            [
                "rc=0",
                line + " || rc=$?",
                'case "$rc" in 0|1) ;; *) exit "$rc" ;; esac',
                "job=" + job,
                'test -s "$job.bbl" || exit 1',
                'if grep -Eq "^(ERROR|FATAL) - " "$job.blg"; then exit 1; fi',
                'if [ "$rc" = 1 ]; then',
                '  grep -q "^WARN - " "$job.blg" || exit 1',
                "fi",
            ]
        )
    if Path(cmd[0]).name not in ("bibtex", "bibtexu"):
        return line
    job = shlex.quote("./" + cmd[1])
    return "\n".join(
        [
            "rc=0",
            line + " || rc=$?",
            'case "$rc" in 0|1) ;; *) exit "$rc" ;; esac',
            "job=" + job,
            'test -s "$job.blg" && test -s "$job.bbl" || exit 1',
            "if grep -Ei " + shlex.quote(BIB_FATAL) + ' "$job.blg"; then exit 1; fi',
            'if [ "$rc" = 1 ]; then',
            '  grep -q "^Warning--" "$job.blg" || exit 1',
            r'  tr "\n" " " < "$job.bbl" | grep -Eq ' + shlex.quote(BBL_PATTERN) + " || exit 1",
            "fi",
        ]
    )


def parse_tex_log_and_blg(log, blg="", main="main.tex"):
    issues = []
    roots = {}
    seen = set()
    for source, body in [("log", log), ("blg", blg)]:
        ls = body.splitlines()
        file = main
        for i, s in enumerate(ls):
            if "fontspec Error" in s:
                s = " ".join(ls[i : i + 3])
            loc = re.match(r"(?:\./)?(.+?\.(?:tex|cls|sty|bib)):(\d+):", s)
            if loc:
                file = loc[1]
            m = re.search(r"(?:input line |lines? |^l\.|---line )(\d+)", s)
            if not m and not loc:
                m = re.search(r"(?m)^l\.(\d+)", "\n".join(ls[i + 1 : i + 7]))
            line = int(loc[2] if loc else m[1] if m else 0)
            cat = next((k for k, v in POL["log"].items() if re.search(v, s, re.I)), None)
            fatal = source == "blg" and re.search(BIB_FATAL, s, re.I)
            if not cat and (fatal or loc or s.startswith("!") or "ERROR -" in s or "LaTeX Error:" in s):
                cat = "other_error"
            if not cat and source == "blg" and (s.startswith("Warning--") or s.startswith("WARN - ")):
                cat = "bib_warning"
            if not cat:
                continue
            key = (cat, file, line, s.strip())
            if key in seen:
                continue
            seen.add(key)
            uid = "D%03d" % (len(issues) + 1)
            if cat in POL["cascade"]:
                roots[file] = (uid, cat, line)
            parent = None
            if file in roots and cat in ("undefined_control_sequence", "syntax_or_brace_error"):
                r_uid, r_cat, r_line = roots[file]
                if r_cat == "missing_package_or_cls" or (line and r_line and abs(line - r_line) <= 25):
                    parent = r_uid
            warn = not fatal and (
                cat in ("overfull_box", "bib_warning")
                or s.startswith("Warning--empty")
                or "Font shape" in s
            )
            issues.append(
                dict(
                    issue_id=uid,
                    stage=source,
                    file=file,
                    line=line,
                    category=cat,
                    severity="advisory" if warn else "blocking",
                    detail=s.strip()[:500],
                    cascade_root_cause_id=parent,
                    root_cause_group=parent or uid,
                )
            )
    return issues


def rollback(w):
    errors = []
    with tempfile.TemporaryDirectory(dir="/tmp") as tmp:
        dest = Path(tmp).resolve()
        for v in manifest(w):
            k = v["relpath"]
            p = safe(dest, k)
            orig = safe(w / "snapshots/raw", k)
            if not orig.exists():
                errors.append(k)
                continue
            write(p, orig.read_bytes())
            if hashfile(p) != v["sha256"]:
                errors.append(k)
    from source_fact_reconciler import diff

    patch = diff(w)
    old = w / "manuscript_diff.patch"
    if old.exists() and old.read_bytes() != patch.encode():
        errors.append("patch drift")
    rec = dict(
        verified=not errors, errors=errors, files=len(manifest(w)), diff_sha256=digest(patch.encode())
    )
    write(w / "rollback_verification.json", rec)
    trace(w, "tex_rollback_verify", **rec)
    return 2 if errors else 0


def degraded_build(w, exc):
    detail = type(exc).__name__ + " " + str(exc)[:200]
    category = "permission_denied" if isinstance(exc, PermissionError) else "io_error"
    status = "toolchain_unavailable"
    issue = dict(
        issue_id="D001",
        stage="preflight",
        file="",
        line=0,
        category=category,
        severity="blocking",
        detail=detail[:500],
        cascade_root_cause_id=None,
        root_cause_group="D001",
    )
    result = dict(
        compile_status=status,
        passes=[],
        tex_passes=0,
        diagnostics=[issue],
        advisory_issues=[],
        root_causes=[issue],
        errors_count=1,
        converged=False,
        missing_or_conflicting_materials=[category + ": " + detail[:200]],
        preview=[],
    )
    mf = dict(
        tex_engine=None,
        engine_version=None,
        versions={},
        bib_backend=None,
        packages={},
        fonts=[],
        package_versions=[],
        commands=[],
        recipe=[],
        pass_hashes=[],
        edited_src_sha256=None,
        compiled_pdf_sha256=None,
        compile_status=status,
        main_tex=None,
        tex_passes=0,
    )
    write(
        w / "build.sh",
        "#!/bin/sh\necho 'build unavailable: preflight failed; see build_result.json' >&2\nexit 1\n",
    )
    write(w / "build_result.json", result)
    write(w / "build_repro_manifest.json", mf)
    trace(w, "tex_build", sha256=hashfile(w / "build_result.json"), manifest_sha256=signature(mf))
    print(status, 0, "TeX passes", 1, "errors")
    return 0


def compile_project(a, w, src):
    plan = locked(w)
    main = plan["main_tex"]
    engine = plan["target_engine"]
    bib = plan["bib_backend"]
    if engine not in RULES["engines"] or bib not in ("bibtex", "biber", "none"):
        raise ValueError("unsupported engine")
    root = w / "tex_build"
    replicate(src, root)
    cwd = safe(root, main).parent
    stem = Path(main).stem
    if stem.startswith("-"):
        raise ValueError("unsafe filename")

    def binary(n):
        if a.stdlib_only:
            return None
        return shutil.which(n, path=str(a.tex_bin_dir) if a.tex_bin_dir else None)

    env = dict(
        os.environ,
        openout_any="p",
        openin_any="p",
        shell_escape="f",
        SOURCE_DATE_EPOCH="1704067200",
        FORCE_SOURCE_DATE="1",
    )
    env["TEXMFOUTPUT"] = str(cwd)
    args = [
        engine,
        "-interaction=nonstopmode",
        "-file-line-error",
        "-no-shell-escape",
        "-recorder",
        Path(main).name,
    ]
    passes = []
    commands = []
    issues = []
    converged = False
    previous = None
    log = blg = ""
    bibdone = False
    need = []
    versions = {}

    def fetch(ext):
        p = cwd / (stem + "." + ext)
        return textfile(p) if p.is_file() else ""

    def execute(cmd):
        rec, out = run(w, [binary(cmd[0]), *cmd[1:]], cwd, a.timeout, tool="tex_compile_pass", env=env)
        commands.append(cmd)
        hashes = {
            k: v for k, v in tree(root).items() if k.endswith((".aux", ".toc", ".bbl", ".out", ".pdf"))
        }
        rec["hashes"] = hashes
        passes.append(rec)
        return rec["returncode"], out, {k: v for k, v in hashes.items() if not k.endswith(".pdf")}

    probe = probe_tex_toolchain(w, src, a.stdlib_only)
    if a.stdlib_only:
        status = "skipped_stdlib_only"
        need = ["external compilation disabled"]
    elif not binary(engine):
        status = "toolchain_unavailable"
        need = [engine]
    else:
        status = "compiled_failed_errors"
        for cmd in (engine, bib):
            if cmd != "none" and binary(cmd):
                _, v = run(w, [binary(cmd), "--version"], cwd, 5, tool="probe", env=env)
                versions[cmd] = v.strip().split("\n")[0][:200]
        for n in range(1, 6):
            rc, out, current = execute(args)
            log = fetch("log") or out
            write(w / "_audit" / f"pass{n}.txt", log)
            issues = parse_tex_log_and_blg(log, blg, main)
            if rc:
                if not issues:
                    issues = parse_tex_log_and_blg(out, blg, main)
                if any(v["category"] in ("missing_package_or_cls", "missing_font") for v in issues):
                    status = "compiled_failed_missing_dependency"
                    need = [
                        v["detail"] for v in issues if v["category"] in POL["cascade"] + ["missing_font"]
                    ]
                else:
                    issues.extend(
                        parse_tex_log_and_blg("! engine exit " + str(rc), main=main)
                        if not issues
                        else []
                    )
                break
            absent = [
                v for v in issues if v["category"] in ("missing_package_or_cls", "missing_font")
            ]
            if absent:
                status = "compiled_failed_missing_dependency"
                need = [v["detail"] for v in absent]
                break
            if (
                bib != "none"
                and not bibdone
                and (
                    re.search(r"\\(?:citation|bibdata)", fetch("aux"))
                    or fetch("bcf")
                    or any("\\citation" in textfile(k) for k in cwd.rglob("*.aux"))
                )
            ):
                if not binary(bib):
                    status = "toolchain_unavailable"
                    need = [bib]
                    break
                rc, out, _ = execute([bib, stem])
                bibdone = True
                blg = fetch("blg") or out
                if rc and not warning_bibtex([bib, stem], rc, fetch("blg"), fetch("bbl")):
                    issues = parse_tex_log_and_blg(log, blg, main)
                    if any(v["category"] == "missing_package_or_cls" for v in issues):
                        status = "compiled_failed_missing_dependency"
                        need = [blg[:200]]
                    break
            rerun = RERUN.search(log)
            if rerun and "biber" in rerun[0].lower() and n > 1:
                bibdone = False
            if n >= 3 and previous == current and not rerun:
                converged = True
                break
            previous = current
    pdf = cwd / (stem + ".pdf")
    preview = []
    pdfhash = None
    if (
        converged
        and pdf.exists()
        and pdf.read_bytes().startswith(b"%PDF-")
        and not any(v["severity"] == "blocking" for v in issues)
    ):
        pdfhash = hashfile(pdf)
        status = "compiled_converged"
        folder = root / "preview"
        ensure_dir(folder)
        if not a.tex_bin_dir and shutil.which("pdftotext"):
            rec, s = run(w, ["pdftotext", "-enc", "UTF-8", str(pdf), "-"], folder, 30, tool="preview")
            write(folder / "rendered.txt", s)
            if rec["returncode"] or re.search(r"\?\?|\[\?\]|\(cid:|�", s):
                status = "compiled_failed_errors"
                issues += parse_tex_log_and_blg("! unresolved PDF text", main=main)
        if not a.tex_bin_dir and shutil.which("pdftoppm"):
            run(
                w,
                ["pdftoppm", "-f", "1", "-singlefile", "-scale-to", "1100", "-png", str(pdf), "page"],
                folder,
                30,
                tool="preview",
            )
        preview = [str(pdf.relative_to(root))] + [
            "preview/" + k for k in tree(folder) if k.endswith(".png")
        ]
    errors = [v for v in issues if v["severity"] == "blocking"]
    if status == "compiled_failed_errors" and not errors:
        errors = parse_tex_log_and_blg(
            "! missing PDF, backend failure or unstable references", main=main
        )
        issues += errors
    result = dict(
        compile_status=status,
        passes=passes,
        tex_passes=sum(cmd[0] == engine for cmd in commands),
        diagnostics=issues,
        advisory_issues=[v["detail"] for v in issues if v["severity"] == "advisory"],
        root_causes=[v for v in issues if not v["cascade_root_cause_id"]],
        errors_count=len(errors),
        converged=converged,
        missing_or_conflicting_materials=need,
        preview=preview,
    )
    recipe = (
        commands
        if status == "compiled_converged"
        else [args] + ([[bib, stem]] if bib != "none" else []) + [args, args]
    )
    script = (
        """#!/bin/sh
set -eu
cd "$(dirname "$0")"
out=$(mktemp -d)
cp -R manuscript_src/. "$out/"
echo "$out"
export openout_any=p openin_any=p shell_escape=f SOURCE_DATE_EPOCH=1704067200 FORCE_SOURCE_DATE=1
[ -n "${TEX_BIN_DIR:-}" ] && export PATH="$TEX_BIN_DIR:$PATH"
cd "$out"
"""
        + "cd "
        + shlex.quote("./" + str(Path(main).parent))
        + "\n"
        + "\n".join(recipe_line(v) for v in recipe)
        + "\n"
    )
    mf = dict(
        tex_engine=engine,
        engine_version=versions.get(engine),
        versions=versions,
        bib_backend=bib,
        packages=probe["packages"],
        fonts=probe["fonts"],
        package_versions=re.findall(r"(?m)^(?:Package:|Document Class:|File:).*", log),
        commands=commands,
        recipe=recipe,
        pass_hashes=[v["hashes"] for v in passes],
        edited_src_sha256=locks(w)["edited_src_manifest_sha256"],
        compiled_pdf_sha256=pdfhash,
        compile_status=status,
        main_tex=main,
        tex_passes=result["tex_passes"],
    )
    write(w / "build.sh", script)
    write(w / "build_result.json", result)
    write(w / "build_repro_manifest.json", mf)
    trace(w, "tex_build", sha256=hashfile(w / "build_result.json"), manifest_sha256=signature(mf))
    print(status, result["tex_passes"], "TeX passes", len(errors), "errors")
    return 2 if status == "compiled_failed_errors" else 0


def main():
    p = parser()
    p.add_argument("--rollback-verify", action="store_true")
    p.add_argument("--timeout", type=int, default=45)
    a = p.parse_args()
    w, src = paths(a)
    if a.rollback_verify:
        return rollback(w)
    try:
        return compile_project(a, w, src)
    except OSError as exc:
        return degraded_build(w, exc)


if __name__ == "__main__":
    cli(main)
