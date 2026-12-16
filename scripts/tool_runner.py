"""Record a bounded, shell-free invocation and retain the full streams."""

from common import *


def run(w, cmd, cwd, timeout=45, retries=0, tool="tool_runner", env=None):
    for attempt in range(min(3, max(0, retries)) + 1):
        start = time.monotonic()
        try:
            p = subprocess.run(
                cmd, cwd=cwd, timeout=timeout, stdin=subprocess.DEVNULL, capture_output=True, env=env
            )
            rc, out, err = p.returncode, p.stdout, p.stderr
        except subprocess.TimeoutExpired as e:
            rc, out, err = 124, e.stdout or b"", b"timeout"
        except OSError as e:
            rc, out, err = 127, b"", str(e).encode()
        key = str(time.time_ns())
        for label, data in [("stdout", out), ("stderr", err)]:
            write(w / "streams" / (key + "." + label), data)
        rec = dict(
            cmd=cmd,
            cwd=str(cwd),
            returncode=rc,
            elapsed=round(time.monotonic() - start, 4),
            stdout_sha256=digest(out),
            stderr_sha256=digest(err),
            stream=key,
            attempt=attempt,
            command=shlex.join(cmd),
        )
        trace(w, tool, **rec)
        if not rc:
            break
    return rec, (out + b"\n" + err).decode("utf8", "replace")


def main():
    p = parser()
    p.add_argument("--timeout", type=int, default=45)
    p.add_argument("--retries", type=int, default=0)
    p.add_argument("cmd", nargs=argparse.REMAINDER)
    a = p.parse_args()
    w, _ = paths(a)
    r, _ = run(w, a.cmd[1:] if a.cmd[:1] == ["--"] else a.cmd, w, a.timeout, a.retries)
    print(str(r)[:480])
    return r["returncode"]


if __name__ == "__main__":
    cli(main)
