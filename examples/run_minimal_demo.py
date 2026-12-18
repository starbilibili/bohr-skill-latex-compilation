"""Replay only the synthetic example. Never use these edits for a new input."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from common import *

EX = ROOT / "examples"


def step(name, *args, expect=0, env=None):
    cmd = [sys.executable, "-B", str(ROOT / "scripts" / (name + ".py")), *map(str, args)]
    p = subprocess.run(cmd, capture_output=True, text=True, env=env, timeout=240)
    if p.returncode != expect:
        raise RuntimeError(name + " " + str(p.returncode) + " " + (p.stdout + p.stderr)[:420])
    return p.stdout


def replay(root, stdlib=False, bin_dir=None, engine=None, source=None, env=None):
    w = root / "work"
    o = root / "output"
    src = w / "edited_src"
    inp = source or EX / "minimal_case"
    d = load(EX / "minimal_case_replay.json")
    plan = d["plan"]
    if engine:
        plan["target_engine"] = engine
    common = ["--work", w]
    out = [*common, "--output", o]
    case = [*out, "--case", inp / "case.json"]
    opts = ["--stdlib-only"] if stdlib else []
    step("tex_project_inventory", *case, "--input", inp, *opts, env=env)
    write(w / "edit_and_build_plan.json", plan)
    step("tex_structure_and_bib_auditor", *common, *opts, expect=2)
    write(w / "initial.json", load(w / "static_audit_report.json"))
    for k, v in d["edits"].items():
        write(src / k, v)
    write(w / "tex_audit_payload.json", d["payload"])
    write(w / "draft.md", d["draft"])
    step("tex_structure_and_bib_auditor", *common, *opts)
    step("tex_compiler_runner", *out, *opts, *(["--tex-bin-dir", bin_dir] if bin_dir else []), env=env)
    step("source_fact_reconciler", *common)
    step("tex_compiler_runner", *common, "--rollback-verify")
    step("contract_compiler", *case, "--append-missing-claims")
    step("consistency_auditor", *case)
    return dict(
        status=load(w / "gate_report.json")["status"],
        compile_status=load(w / "build_result.json")["compile_status"],
        static=hashfile(w / "static_audit_report.json"),
        source=signature(tree(src)),
        provenance=hashfile(w / "reconciled_provenance.json"),
    )


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--stdlib-only", action="store_true")
    p.add_argument("--engine", choices=list(RULES["engines"]))
    p.add_argument("--keep-out", type=Path, metavar="DIR")
    a = p.parse_args()
    if a.keep_out:
        root = a.keep_out.resolve()
        if root.is_relative_to(ROOT):
            raise ValueError("--keep-out must stay outside the submission package")
        ensure_dir(root)
        result = replay(root, a.stdlib_only, engine=a.engine)
        print(dump(result))
        for k in (
            "work/gate_report.json",
            "work/build_result.json",
            "output/result.json",
            "output/report.md",
            "output/final_reply_brief.md",
            "output/manuscript_src",
        ):
            print("kept:", root / k)
        return
    with tempfile.TemporaryDirectory(dir="/tmp") as tmp:
        print(dump(replay(Path(tmp).resolve(), a.stdlib_only, engine=a.engine)))


if __name__ == "__main__":
    cli(main)
