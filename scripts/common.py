"""Local parsers and shared I/O. All positions refer to the input, never a renamed copy."""

import base64
import copy
import csv
import hashlib
import io
import json
import math
import os
import re
import shlex
import subprocess
import sys
import tempfile
import time
import unicodedata
import xml.etree.ElementTree as ET
import zipfile
import zlib
from html.parser import HTMLParser
from pathlib import Path

VERSION = "1.0"
ROOT = Path(__file__).resolve().parents[1]


def digest(data):
    return hashlib.sha256(data).hexdigest()


def estimate_tokens(s):
    return math.ceil(sum(0.25 if ord(ch) < 128 else 1.5 for ch in s))


def hashfile(path):
    h = hashlib.sha256()
    with open(path, "rb") as stream:
        for chunk in iter(lambda: stream.read(1048576), b""):
            h.update(chunk)
    return h.hexdigest()


def uid(*values):
    return digest(json.dumps(values, ensure_ascii=False, sort_keys=True).encode())[:20]


def dump(obj):
    return json.dumps(obj, ensure_ascii=False, indent=2, allow_nan=False) + "\n"


def load(path):
    return json.loads(Path(path).read_text("utf-8-sig"))


def ensure_dir(path):
    path = Path(path)
    if path.is_symlink():
        raise ValueError("unsafe directory")
    if path.exists():
        return
    ensure_dir(path.parent)
    path.mkdir(exist_ok=True)
    try:
        os.chmod(path, 0o755)
    except OSError:
        pass


def write(path, value):
    path = Path(path)
    ensure_dir(path.parent)
    data = (
        value
        if isinstance(value, bytes)
        else (value if isinstance(value, str) else dump(value)).encode("utf8")
    )
    tmp = tempfile.NamedTemporaryFile(dir=path.parent, suffix=".tmp", delete=False)
    tmp_path = Path(tmp.name)
    try:
        with tmp:
            tmp.write(data)
        try:
            os.chmod(tmp_path, 0o644)
        except OSError:
            pass
        os.replace(tmp_path, path)
    finally:
        tmp_path.unlink(missing_ok=True)


def normalize(s, join=False):
    s = unicodedata.normalize("NFKC", s).replace("\u00ad", "")
    s = re.sub("[‐‑‒–—―−]", "-", s)
    s = s.translate(str.maketrans("‘’“”", "''\"\""))
    if join:
        s = re.sub(r"(?<=\w)-[ \t]*\n\s*(?=\w)", "", s)
    return re.sub(r"\s+", " ", re.sub(r"-\s*\n\s*", "-", s)).strip()


TYPES = {
    "array": list,
    "object": dict,
    "string": str,
    "integer": int,
    "number": (float, int),
    "boolean": bool,
    "null": type(None),
}


def obj(v):
    return v if isinstance(v, dict) else {}


def arr(v):
    return v if isinstance(v, list) else []


def string(v):
    return v.strip() if isinstance(v, str) else ""


def unique(values):
    return list(dict.fromkeys(values))


def signature(value):
    return digest(json.dumps(value, sort_keys=True, ensure_ascii=False, default=str).encode())


def lines(rows):
    return "".join(json.dumps(x, ensure_ascii=False, default=str) + "\n" for x in rows)


def readlines(path):
    text = Path(path).read_text("utf-8-sig").strip()
    if not text:
        return []
    if text.startswith("["):
        data = json.loads(text)
        return data if isinstance(data, list) else [data]
    return [json.loads(x) for x in text.splitlines() if x.strip()]


def csv_text(rows, keys):
    out = io.StringIO()
    w = csv.writer(out, lineterminator="\n")
    w.writerow(keys)
    for row in rows:
        w.writerow(
            [
                (
                    json.dumps(row[k], ensure_ascii=False)
                    if isinstance(row.get(k), (list, dict))
                    else row.get(k)
                )
                for k in keys
            ]
        )
    return out.getvalue()


def decode_text(data):
    candidates = ["utf-8-sig"]
    if data.startswith((b"\xff\xfe", b"\xfe\xff")):
        candidates.append("utf-16")
    for enc in candidates + ["gb18030", "cp1252"]:
        try:
            text = data.decode(enc)
        except UnicodeError:
            continue
        notes = [] if enc == "utf-8-sig" else ["decoded_as:" + enc]
        if "\0" in text:
            notes.append("nul_bytes")
        return text, enc, notes
    return data.decode("cp1252", "replace"), "cp1252", ["undecodable_bytes"]


PDF_BACKENDS = {
    "fitz": """import fitz
doc=fitz.open(p)
if doc.needs_pass and not doc.authenticate(''): raise ValueError('locked')
pages=[x.get_text('text') for x in doc]""",
    "pdftotext": None,
    "pypdf": """from pypdf import PdfReader
doc=PdfReader(p)
if doc.is_encrypted and not doc.decrypt(''): raise ValueError('locked')
pages=[x.extract_text() or '' for x in doc.pages]""",
    "pdfminer": "from pdfminer.high_level import extract_text\npages=extract_text(p).split('\\f')",
    "pdfplumber": "import pdfplumber\npages=[x.extract_text() or '' for x in pdfplumber.open(p,password='').pages]",
}


BAD_GLYPH = re.compile(r"�|\(cid:\d+\)")
UNSAFE_CONTROL = re.compile(r"[\x00-\x08\x0e-\x1f]")
MIN_READABLE = 20


def clean(s):
    return any(c.isalnum() for c in s) and not (BAD_GLYPH.search(s) or UNSAFE_CONTROL.search(s))


def pdfstr(b):
    if not isinstance(b, bytes):
        return str(b or "")
    if b.startswith((b"\xfe\xff", b"\xff\xfe")):
        return b.decode("utf-16", "replace")
    try:
        return b.decode()
    except UnicodeError:
        return b.decode("cp1252", "replace")


LEX = re.compile(rb"%[^\r\n]*|<<|>>|<[a-fA-F0-9\s]*>|\[|\]|\(|/?[^\s<>\[\]()%/]+")
REF = re.compile(rb"(\d+)\s+\d+\s+R\b")


def pdf_tokens(data):
    i = 0
    while True:
        m = LEX.search(data, i)
        if not m:
            return
        t, i = m[0], m.end()
        if t.startswith(b"%"):
            continue
        if t == b"(":
            depth, buf = 1, bytearray()
            while i < len(data) and depth:
                c = data[i : i + 1]
                i += 1
                if c == b"\\":
                    octal = re.match(rb"[0-7]{1,3}", data[i : i + 3])
                    if octal:
                        buf.append(int(octal[0], 8) % 256)
                        i += len(octal[0])
                        continue
                    c = data[i : i + 1]
                    i += 1
                    if c in (b"\r", b"\n"):
                        i += int(c == b"\r" and data[i : i + 1] == b"\n")
                        continue
                    c = {b"n": b"\n", b"r": b"\r", b"t": b"\t", b"b": b"\b", b"f": b"\f"}.get(c, c)
                else:
                    depth += (c == b"(") - (c == b")")
                if depth:
                    buf.extend(c)
            yield bytes(buf)
        elif t.startswith(b"<") and t != b"<<":
            h = b"".join(t[1:-1].split())
            yield bytes.fromhex((h + b"0" * (len(h) % 2)).decode())
        elif re.fullmatch(rb"[+-]?(?:\d+\.?\d*|\.\d+)", t):
            ref = REF.match(data, m.start())
            if ref:
                yield (int(t),)
                i = ref.end()
            else:
                yield float(t) if b"." in t else int(t)
        else:
            yield t.decode("latin1")


def values(stream):
    for t in stream:
        if t in ("]", ">>"):
            return
        if t in ("[", "<<"):
            a = list(values(stream))
            yield a if t == "[" else dict(zip(a[::2], a[1::2]))
        else:
            yield t


def pdf_lines(stream, maps):
    x = y = ox = oy = leading = 0
    sx = sy = 1
    size, font, stack, spans = 12, "", [], []
    ctm = (1, 0, 0, 1, 0, 0)
    saved = []

    def point(x, y):
        a, b, c, d, e, f = ctm
        return a * x + c * y + e, b * x + d * y + f

    for op in values(pdf_tokens(stream)):
        if not isinstance(op, str) or op.startswith("/"):
            stack.append(op)
            continue
        args, stack = stack, []
        if op == "q":
            saved.append(ctm)
        elif op == "Q" and saved:
            ctm = saved.pop()
        elif op == "cm" and len(args) >= 6:
            a, b, c, d, e, f = args[-6:]
            A, B, C, D, _, _ = ctm
            ctm = (a * A + b * C, a * B + b * D, c * A + d * C, c * B + d * D, *point(e, f))
        elif op == "BT":
            x = y = ox = oy = 0
            sx = sy = 1
        elif op == "Tf":
            font, size = args[-2:]
        elif op == "Tm":
            sx, sy = args[-6], args[-3]
            x, y = ox, oy = args[-2:]
        elif op in ("Td", "TD"):
            if op == "TD":
                leading = -args[-1]
            x = ox = ox + sx * args[-2]
            y = oy = oy + sy * args[-1]
        elif op == "TL":
            leading = args[-1]
        elif op in ("T*", "'", '"', "Tj", "TJ"):
            if op in ("T*", "'", '"'):
                x = ox
                y = oy = oy - sy * leading
            if op == "T*":
                continue
            cmap = maps.get(font, {})

            def decode(raw):
                if not cmap:
                    return pdfstr(raw)
                n = len(next(iter(cmap)))
                return "".join(cmap.get(raw[i : i + n], "�") for i in range(0, len(raw), n))

            s = "".join(
                decode(v) if isinstance(v, bytes) else (" " if v < -120 else "")
                for v in (args[-1] if op == "TJ" else [args[-1]])
            )
            width = sx * size * sum(1 if ord(c) > 255 else 0.5 for c in s)
            X, Y = point(x, y)
            if s.strip():
                spans.append((X, Y, s, abs(point(x + width, y)[0] - X), abs(sy * size * ctm[3])))
            x += width
    return spans


def ordered(spans, width):
    rows = sorted(spans, key=lambda s: (-round(s[1], 1), s[0]))
    left = [s for s in rows if s[0] < width * 0.45 and s[0] + s[3] <= width * 0.54]
    right = [s for s in rows if s[0] >= width * 0.48]
    if min(len(left), len(right)) >= 2 and max(min(s[1] for s in col) for col in (left, right)) <= min(
        max(s[1] for s in col) for col in (left, right)
    ):
        top = max(s[1] for s in right)
        return (
            [s for s in rows if s[1] > top]
            + [s for s in left if s[1] <= top]
            + [s for s in right]
            + [s for s in rows if s not in left + right and s[1] <= top]
        ), True
    return rows, False


def cmap_for(data):
    out = {}
    for kind, block in re.findall(rb"beginbf(char|range)(.*?)endbf\1", data, re.S):
        entries = values(pdf_tokens(block))
        for first in entries:
            last = first if kind == b"char" else next(entries)
            dest = next(entries)
            start = int.from_bytes(first, "big")
            count = min(65536, int.from_bytes(last, "big") - start + 1)
            for j in range(count):
                key = (start + j).to_bytes(len(first), "big")
                if isinstance(dest, list):
                    value = dest[j]
                else:
                    value = (int.from_bytes(dest, "big") + j).to_bytes(len(dest), "big")
                out[key] = value.decode("utf-16-be", "replace")
    return out


def parse_pdf(data, path, stdlib):
    if b"%PDF-" not in data[:1024] or b"%%EOF" not in data[-2048:]:
        raise ValueError("truncated_pdf")
    objects, streams, issues = {}, {}, []

    def resolve(obj):
        return objects.get(obj[0]) if isinstance(obj, tuple) else obj

    def dictionary(ref):
        obj = resolve(ref)
        return obj if isinstance(obj, dict) else {}

    def numbers(ref):
        seq = resolve(ref)
        if not isinstance(seq, list):
            return []
        try:
            vals = [float(resolve(v)) for v in seq]
            return (
                [int(v) if v.is_integer() else v for v in vals] if all(map(math.isfinite, vals)) else []
            )
        except (TypeError, ValueError, OverflowError):
            return []

    for m in re.finditer(rb"(?s)(\d+)\s+\d+\s+obj\b(.*?)endobj", data):
        num = int(m[1])
        parts = re.split(rb"\bstream\r?\n|\bstream\r", m[2], 1)
        obj = next(values(pdf_tokens(parts[0])), None)
        objects[num] = obj
        if len(parts) > 1:
            raw = parts[1].rsplit(b"endstream", 1)[0]
            filters = obj.get("/Filter") or [] if isinstance(obj, dict) else []
            if isinstance(filters, str):
                filters = [filters]
            if isinstance(obj, dict) and obj.get("/Subtype") == "/Image":
                continue
            try:
                for filt in filters:
                    if filt in ("/ASCII85Decode", "/A85"):
                        raw = raw.strip()
                        if raw.endswith(b"~>") and not raw.startswith(b"<~"):
                            raw = b"<~" + raw
                        raw = base64.a85decode(raw, adobe=True)
                    elif filt in ("/ASCIIHexDecode", "/AHx"):
                        h = b"".join(raw.strip().rstrip(b">").split())
                        raw = bytes.fromhex((h + b"0" * (len(h) % 2)).decode())
                    elif filt in ("/FlateDecode", "/Fl"):
                        raw = zlib.decompress(raw)
                    else:
                        raise ValueError("unsupported PDF filter")
            except (ValueError, zlib.error):
                issues.append("stream_decode_error")
                continue
            streams[num] = raw
            if isinstance(obj, dict) and obj.get("/Type") == "/ObjStm":
                try:
                    first = int(obj["/First"])
                    idx = list(map(int, raw[:first].split()))
                    if not 0 < first < len(raw) or not idx or len(idx) % 2:
                        raise ValueError("invalid index")
                    for k, off in zip(idx[::2], idx[1::2]):
                        if not 0 <= off < len(raw) - first:
                            raise ValueError("invalid offset")
                        objects[k] = next(values(pdf_tokens(raw[first + off :])))
                except (KeyError, ValueError, TypeError, OverflowError, StopIteration, RecursionError):
                    issues.append("invalid_object_stream")
    meta, marks, pages, columns = {}, [], [], []
    tree, seen = [], set()

    def descend(node, inherited):
        d = resolve(node)
        if not isinstance(d, dict) or id(d) in seen:
            return
        seen.add(id(d))
        params = {**inherited, **{k: d[k] for k in ["/MediaBox", "/Resources", "/Rotate"] if k in d}}
        if d.get("/Type") == "/Page":
            tree.append({**params, **d})
        for child in resolve(d.get("/Kids")) or []:
            descend(child, params)

    for d in objects.values():
        if isinstance(d, dict) and d.get("/Type") == "/Catalog":
            descend(d.get("/Pages"), {})
    if not tree:
        tree = [d for d in objects.values() if isinstance(d, dict) and d.get("/Type") == "/Page"]
        issues.append("page_order_unverified")
    if not tree:
        raise ValueError("no_page_tree")
    has_content = False
    for p, d in enumerate(tree, 1):
        media = numbers(d.get("/MediaBox"))
        if len(media) != 4:
            media = [0, 0, 612, 792]
        contents = d.get("/Contents")
        refs = resolve(contents) if isinstance(resolve(contents), list) else [contents]
        spans, maps = [], {}
        resources = dictionary(d.get("/Resources"))
        for name, ref in dictionary(resources.get("/Font")).items():
            font = dictionary(ref)
            to = font.get("/ToUnicode")
            if isinstance(to, tuple):
                try:
                    maps[name] = cmap_for(streams[to[0]])
                except Exception:
                    issues.append("unsupported_cmap")
            elif font.get("/Subtype") == "/Type0":
                issues.append("missing_cmap")
        for ref in refs:
            if isinstance(ref, tuple):
                try:
                    has_content |= bool(streams[ref[0]].strip())
                    spans.extend(pdf_lines(streams[ref[0]], maps))
                except Exception:
                    issues.append("unsupported_page_stream")
        rows, two = ordered(spans, media[2] - media[0])
        if two:
            columns.append(p)
        pages.append("\n".join(s[2] for s in rows))
        for ref in resolve(d.get("/Annots")) or []:
            rect = numbers(dictionary(ref).get("/Rect"))
            if len(rect) == 4:
                x, y, u, v = rect
                marks.append({"rect": [min(x, u), min(y, v), max(x, u), max(y, v)]})
    backend = "stdlib"
    return dict(
        text="\f".join(pages),
        annotations=marks,
        metadata=meta,
        issues=sorted(set(issues)),
        two_column_pages=columns,
        backend=backend,
        empty_pages=[i for i, s in enumerate(pages, 1) if not s.strip()],
    )


def extract_pdf(path, stdlib_only=False):
    path = Path(path).resolve()
    raw = path.read_bytes()
    locked = bool(re.search(rb"/Encrypt\s+(?:\d+\s+\d+\s+R\b|<<)", raw))
    images = len(re.findall(rb"/Subtype\s*/Image\b", raw))
    issues = []
    attempts = []
    text = ""
    engine = "none"
    base = {}
    best_fallback = None

    def consider(out, name):
        nonlocal text, engine, best_fallback
        # Only external readers can decrypt a PDF with an empty user password.
        if locked and name == "stdlib":
            return False
        if clean(out):
            text, engine = out, name
            return True
        readable, lost = BAD_GLYPH.subn("", out)
        count = sum(c.isalnum() for c in readable)
        if count >= MIN_READABLE and lost * 10 < count + lost:
            score = (count, -lost)
            if best_fallback is None or score > best_fallback[0]:
                best_fallback = score, name, UNSAFE_CONTROL.sub("", out)
        return False

    if b"%%EOF" not in raw[-2048:] or b"%PDF-" not in raw[:1024]:
        issues.append("truncated_pdf")
    else:
        if not stdlib_only:
            for name, script in PDF_BACKENDS.items():
                cmd = ["pdftotext", "-enc", "UTF-8", str(path), "-"]
                if script:
                    cmd = [
                        sys.executable,
                        "-B",
                        "-c",
                        "import sys\np=sys.argv[1]\n"
                        + script
                        + "\nsys.stdout.buffer.write('\\f'.join(pages).encode())",
                        str(path),
                    ]
                attempts.append(name)
                try:
                    out = subprocess.run(cmd, capture_output=True, check=True, timeout=30).stdout.decode(
                        "utf8", errors="replace"
                    )
                    if consider(out, name):
                        break
                except (subprocess.SubprocessError, OSError):
                    pass
        try:
            base = parse_pdf(raw, path, True)
            issues.extend(base["issues"])
            if not text and not locked:
                attempts.append("stdlib")
                consider(base["text"], "stdlib")
        except Exception as exc:
            issues.append("stdlib:" + str(exc)[:120])
    status = "ok"
    if not text and best_fallback:
        _, engine, text = best_fallback
        issues.append("partial_glyph_loss")
    elif not text and (locked or "truncated_pdf" in issues or not images):
        status = "corrupt_or_encrypted"
    elif images and sum(c.isalnum() for c in text) < min(MIN_READABLE, max(8, images * 3)):
        status = "unextractable_scan_layer"
    # Stream exporters terminate pages. Page-list backends only join them.
    if engine in ("pdftotext", "pdfminer"):
        text = text.rstrip("\r\n \t")
        n = text.count("\f") + 1
        real_blank = n in (base.get("empty_pages") or []) and n == base["text"].count("\f") + 1
        if not real_blank:
            text = text.removesuffix("\f")
    pages = [(i, p.splitlines()) for i, p in enumerate(text.split("\f"), 1)] if status == "ok" else []
    meta = base.get("metadata") or {}
    if status == "ok" and any(not any(s.strip() for s in ls) for _, ls in pages):
        issues.append("empty_pdf_page")
    return dict(
        pages=pages,
        metadata=meta,
        status=status,
        extractor=engine,
        issues=issues,
        encrypted=locked,
        attempts=attempts,
        two_column_pages=base.get("two_column_pages") or [],
        annotations=base.get("annotations") or [],
    )


def quote_in_text(quote, text):
    if not string(quote) or not string(text):
        return False

    def form(s):
        return normalize(re.sub(r"(?<=\w)[-‐‑]\s*\n\s*(?=\w)", "\ue000", s))

    hay = form(text)
    for join in (False, True):
        parts = [p.strip() for p in re.split(r"\.{3,}", normalize(quote, join))]
        if len(parts) > 1 and any(
            len(re.findall("[A-Za-z]", p)) < 8 and len(re.findall("[\u3400-\u9fff]", p)) < 4
            for p in parts
        ):
            continue
        pos = 0
        for part in parts:
            if not part:
                break
            if "\ue000" in hay or part[0].isdigit() or part[-1].isdigit():
                pattern = "\ue000?".join("[-\ue000]" if c == "-" else re.escape(c) for c in part)
                if part[0].isdigit():
                    pattern = r"(?<![\d.])" + pattern
                if part[-1].isdigit():
                    pattern = pattern + r"(?!\d|\.\d)"
                m = re.search(pattern, hay[pos:])
                if not m:
                    break
                pos += m.end()
            else:
                index = hay.find(part, pos)
                if index < 0:
                    break
                pos = index + len(part)
        else:
            return True
    return False


ANCHOR = re.compile(r"(?<![A-Za-z0-9_])[A-Za-z0-9_.-]+:p\d+:l\d+(?![A-Za-z0-9_])")


def compact(text):
    def cap(line):
        found = list(ANCHOR.finditer(line))
        if len(found) <= 12:
            return line
        rest = ANCHOR.sub("", line[found[12].start() :])
        return (
            line[: found[12].start()].rstrip(" ,|[]–-")
            + f"…(+{len(found) - 12})"
            + rest.strip(" ,|[]–-")
        )

    return "\n".join(cap(line) for line in text.split("\n"))


def leaves_references(title, line):
    if len(title) > 80 or re.search(
        r"[.。!?]$|https?://|www\.|doi|10\.\d{4,9}/|(?:19|20)\d{2}|\b(?:press|publisher\w*|springer|elsevier|wiley|proceedings|journal|vol|pp?|pages?|eds?|et al|review)\b|出版社|综述|第.+页|\d+\s*[-–—]\s*\d+",
        title,
        re.I,
    ):
        return False
    return bool(
        re.match(
            r"^(?:#|\d|[IVXLCDM]+[. ]|第|Appendix|Supplementary|Supporting Information|Extended Data|附录|补充材料)",
            line.strip(),
            re.I,
        )
    )


import argparse, shutil, datetime
from decimal import Decimal

RULES = load(ROOT / "config/tex_rules_and_packages.yaml")
POL = load(ROOT / "config/provenance_and_audit.yaml")
SOURCE = set(
    ".tex .bib .bst .bbx .cbx .sty .cls .cfg .def .clo .ltx .tikz .ist .lbx .png .jpg .jpeg .eps .pdf .csv .dat".split()
)


def schema(name):
    return load(ROOT / "schemas" / (name + ".schema.json"))


def safe(root, name):
    root_r = root.resolve()
    p = root_r / name
    if (
        root.is_symlink()
        or not name
        or Path(name).is_absolute()
        or ".." in Path(name).parts
        or not p.resolve().is_relative_to(root_r)
        or any(
            root_r.joinpath(*Path(name).parts[:i]).is_symlink()
            for i in range(1, len(Path(name).parts) + 1)
        )
    ):
        raise ValueError("unsafe path " + str(name))
    return p


def tree(root):
    d = {}
    for f in sorted(root.rglob("*")):
        if f.is_symlink():
            raise ValueError("symlink " + f.name)
        if f.is_file():
            d[f.relative_to(root).as_posix()] = hashfile(f)
    return d


def replicate(src, dst):
    if dst.is_symlink():
        raise ValueError("unsafe destination")
    if dst.exists():
        shutil.rmtree(dst)
    ensure_dir(dst)
    for k in tree(src):
        write(safe(dst, k), (src / k).read_bytes())


def textfile(p):
    return decode_text(p.read_bytes())[0]


def _redact_cmd(w, argv):
    roots = [(ROOT.resolve(), "$S"), (Path(w).resolve(), "$W")]
    inv_p = Path(w) / "tex_inventory.json"
    if inv_p.is_file():
        try:
            inv = load(inv_p)
            if inv.get("input"):
                roots.append((Path(inv["input"]).resolve(), "$I"))
        except Exception:
            pass
    roots.sort(key=lambda pair: len(str(pair[0])), reverse=True)
    out = []
    for arg in argv:
        try:
            rp = Path(arg).resolve()
            replaced = False
            for base, tag in roots:
                if rp.is_relative_to(base):
                    tail = rp.relative_to(base).as_posix()
                    arg = tag if tail == "." else tag + "/" + tail
                    replaced = True
                    break
            if not replaced and Path(arg).is_absolute():
                arg = rp.name
        except (OSError, ValueError):
            pass
        out.append(arg)
    return shlex.join(["python3", "-B", *out])


def trace(w, tool, **kw):
    path = Path(w) / "stage_trace.json"
    events = readlines(path) if path.is_file() else []
    events.append(
        dict(
            tool=tool,
            replay_cmd=_redact_cmd(w, sys.argv),
            time=time.time(),
            **kw,
        )
    )
    write(path, events)


class TraceLogger:
    def __init__(self, w):
        self.work = w

    def log(self, tool, **kw):
        trace(self.work, tool, **kw)


def cli(fn):
    try:
        sys.exit(fn() or 0)
    except Exception as e:
        print((type(e).__name__ + " " + str(e))[:450], file=sys.stderr)
        sys.exit(2)


def parser():
    p = argparse.ArgumentParser()
    for k in (
        "work",
        "src",
        "input",
        "output",
        "case",
        "task",
        "plan",
        "payload",
        "draft-report",
        "tex-bin-dir",
    ):
        p.add_argument("--" + k, type=lambda v: Path(v).resolve(), required=k == "work")
    p.add_argument("--stdlib-only", action="store_true")
    return p


def paths(a):
    w = a.work
    src = a.src or w / "edited_src"
    if src != w / "edited_src" or src.is_symlink():
        raise ValueError("expected edited_src")
    roots = [w, a.output, a.input]
    if (w / "tex_inventory.json").exists():
        roots.append(Path(load(w / "tex_inventory.json")["input"]))
    for x in roots:
        for y in roots:
            if x and y and x != y and x.is_relative_to(y):
                raise ValueError("overlapping roots")
    if w in roots[1:] or (a.output and a.output in roots[2:]):
        raise ValueError("same root")
    ensure_dir(w)
    return w, src


def manifest(w):
    return load(w / "snapshot_manifest.json")["files"]


def locks(w):
    return dict(
        rules_sha256=signature([tree(ROOT / "config"), tree(ROOT / "schemas")]),
        edit_plan_sha256=hashfile(w / "edit_and_build_plan.json"),
        edited_src_manifest_sha256=signature(tree(w / "edited_src")),
    )


def locked(w):
    plan = load(w / "frozen_edit_plan.json")
    if locks(w) != load(w / "tex_plan_lock.json") or plan != load(w / "edit_and_build_plan.json"):
        raise ValueError("lock drift")
    return plan


def missing(v):
    return v is None or str(v).strip() in POL["missing"]


def aslist(v):
    return v if isinstance(v, list) else [v] if v else []


def prose(v):
    if isinstance(v, str):
        yield v
    elif isinstance(v, list):
        for x in v:
            yield from prose(x)
    elif isinstance(v, dict):
        for k, x in v.items():
            if k in ("resolved_count", "line") and str(x).isdigit():
                continue
            if k not in (
                "raw_task",
                "sources",
                "source",
                "quote",
                "source_value_or_quote",
                "uncertainty",
                "anchors",
                "id",
                "category",
                "source_anchor",
                "tex_location",
            ) and not k.endswith("_quote"):
                yield from prose(x)


def overclaim_scan(value, compiled=False):
    bad = []
    for s in prose(value):
        for clause in re.split(r"[，。；,;!\n]|但|然而|\bbut\b", s):
            for m in re.finditer(
                POL["absolute"] + ("" if compiled else "|" + POL["compiled"]), clause, re.I
            ):
                if not re.search(
                    POL["negative"], clause[max(0, m.start() - 22) : m.start()], re.I
                ) and not re.search(r"需人工确认|尚未核实", clause[m.end() : m.end() + 12]):
                    bad.append("overclaim:" + m[0])
    return bad


BODY_HEADING = re.compile(
    r"^(?:(?:\d+(?:\.\d+)*\.?|[IVXLCDM]+\.)\s+)?(?:Methods?|Results?|Discussion|Conclusions?|Introduction|Materials and methods|Appendix|Supplementary|Supporting Information|Extended Data|Abstract|Acknowledgments?)\b|^(?:附录|补充材料|方法|结果|讨论|结论)",
    re.I,
)
ABSTRACT_LABEL = re.compile(r"^(Methods?|Results?|Background|Conclusions?|Objective)[:：]", re.I)


def chunks(name, text, page=1):
    ref = False
    fence = ""
    abstract = False
    for i, line in enumerate(text.splitlines(), 1):
        title = line.strip().lstrip("# ").strip()
        code = bool(fence)
        if title.startswith(("~~~", chr(96) * 3)):
            code = True
            fence = "" if fence == title[:3] else fence or title[:3]
        if not code:
            if re.fullmatch(
                r"(?:\d+\.?\s*)?(References|Bibliography|Works Cited|参考文献)[:：]?", title, re.I
            ):
                ref = True
            elif BODY_HEADING.match(title) and not (abstract and ABSTRACT_LABEL.match(title)):
                if leaves_references(title, line):
                    ref = False
                abstract = title.lower().startswith("abstract")
        yield dict(
            file=name,
            page=page,
            line=i,
            anchor=f"{name}:p{page}:l{i}",
            text=line,
            reference=ref,
            code=code,
        )


def evidence(w):
    rows = readlines(w / ("source_chunks.json" if (w / "source_chunks.json").is_file() else "source_chunks.jsonl"))
    return {v["anchor"]: v["text"] for v in rows if not v["reference"]}


def anchored(ev, anchor, q):
    if not string(anchor) or anchor not in ev or not string(q):
        return False
    k, i = anchor.rsplit(":l", 1)
    if quote_in_text(q, ev[anchor]):
        return True
    # A multi-line anchor must begin on the cited line and end on the last used line.
    window = ev[anchor]
    for j in range(1, 12):
        line = ev.get(k + ":l" + str(int(i) + j))
        if line is None:
            break
        window += "\n" + line
        if quote_in_text(q, window):
            return not quote_in_text(q, window.partition("\n")[2])
    return False


def xlsx(path):
    def xml(k):
        return ET.fromstring(z.read(k))

    def content(x):
        return "".join(t.text or "" for t in x.iterfind(".//{*}t"))

    with zipfile.ZipFile(path) as z:
        shared = (
            [content(x) for x in xml("xl/sharedStrings.xml")]
            if "xl/sharedStrings.xml" in z.namelist()
            else []
        )
        dates = set()
        if "xl/styles.xml" in z.namelist():
            styles = xml("xl/styles.xml")
            custom = {
                x.get("numFmtId"): re.sub(r'\[[^]]*\]|"[^"]*"|\\.', "", x.get("formatCode") or "")
                for x in styles.findall(".//{*}numFmt")
            }
            for i, x in enumerate(styles.findall("{*}cellXfs/{*}xf")):
                f = x.get("numFmtId") or "0"
                if int(f) in [*range(14, 23), 45, 46, 47] or re.search(
                    "[ymdhs]", custom.get(f) or "", re.I
                ):
                    dates.add(i)
        for k in sorted(z.namelist()):
            if not re.match(r"xl/worksheets/[^/]+\.xml$", k):
                continue
            rows = []
            for r in xml(k).iterfind(".//{*}row"):
                row = []
                for c in r.findall("{*}c"):
                    col = 0
                    for a in re.findall("[A-Z]", c.get("r") or ""):
                        col = 26 * col + ord(a) - 64
                    row += [""] * (min(16384, col) - 1 - len(row))
                    v = c.findtext("{*}v") or ""
                    t = c.get("t") or "n"
                    if t == "inlineStr":
                        v = content(c)
                    elif t == "s" and v:
                        v = shared[int(v)]
                    elif t == "n" and v and int(c.get("s") or 0) in dates:
                        v = (
                            (datetime.datetime(1899, 12, 30) + datetime.timedelta(days=float(v)))
                            .isoformat()
                            .removesuffix("T00:00:00")
                        )
                    row.append(v)
                rows.append(row)
            yield Path(k).stem, rows


KEYS = set(
    "properties required type enum const additionalProperties oneOf anyOf allOf items $ref $defs definitions "
    "nullable pattern minimum maximum minLength maxLength minItems maxItems uniqueItems not patternProperties "
    "minProperties maxProperties dependentRequired dependentSchemas contains minContains maxContains "
    "prefixItems unevaluatedProperties unevaluatedItems propertyNames if then else $anchor $dynamicRef "
    "$comment contentMediaType contentEncoding exclusiveMinimum exclusiveMaximum multipleOf".split()
)


def discover_output_contract(case_obj, notes=None):
    notes = notes if notes is not None else []

    def parse(x):
        if isinstance(x, str) and x.strip().startswith("{"):
            try:
                return json.loads(x)
            except ValueError:
                pass
        return x

    d = parse(obj(case_obj).get("output_contract"))
    if isinstance(d, bool):
        return d
    if d is None or isinstance(d, (dict, str, list)) and not d:
        return schema("result_fallback")
    for _ in range(6):
        if not isinstance(d, dict):
            break
        child = next(
            (
                v
                for k in (
                    "schema",
                    "json_schema",
                    "output_schema",
                    "result_schema",
                    "result_json",
                    "response_schema",
                    "result_json_schema",
                )
                if isinstance((v := parse(d.get(k))), bool)
                or isinstance(v, dict)
                and KEYS.intersection(v)
            ),
            None,
        )
        if child is None:
            break
        d = child
    if isinstance(d, bool):
        return d
    if isinstance(d, dict) and KEYS.intersection(d):
        return d
    fields = obj(obj(d).get("fields")) or obj(d)
    props = {
        k: ({"type": v} if isinstance(v, str) else v)
        for k, v in fields.items()
        if isinstance(v, str) and v in TYPES or KEYS.intersection(obj(v))
    }
    if not props:
        notes.append("text_spec: review manually")
    return {"type": "object", "properties": props}


def json_eq(a, b):
    if isinstance(a, bool) != isinstance(b, bool):
        return False
    if isinstance(a, list) and isinstance(b, list):
        return len(a) == len(b) and all(json_eq(x, y) for x, y in zip(a, b))
    if isinstance(a, dict) and isinstance(b, dict):
        return a.keys() == b.keys() and all(json_eq(a[k], b[k]) for k in a)
    return a == b


def resolve_spec(s, root):
    if isinstance(s, bool):
        return s
    s = obj(s)
    seen = set()
    while isinstance(s, dict) and "$ref" in s:
        ref = s["$ref"]
        if ref == "#" and ref not in seen:
            target = root
        elif string(ref).startswith("#/") and ref not in seen:
            target = root
            for k in ref[2:].split("/"):
                k = k.replace("~1", "/").replace("~0", "~")
                if isinstance(target, dict) and k in target:
                    target = target[k]
                elif isinstance(target, list) and k.isdigit() and int(k) < len(target):
                    target = target[int(k)]
                else:
                    raise ValueError("unsupported reference")
        else:
            raise ValueError("unsupported reference")
        seen.add(ref)
        siblings = {k: x for k, x in s.items() if k != "$ref"}
        if isinstance(target, bool):
            s = target if target is False or not siblings else siblings
        else:
            s = {**obj(target), **siblings}
    return s


def validate_against_contract(value, contract, notes=None):
    errors = []

    def bound(s, k):
        v = s.get(k)
        return v if isinstance(v, (int, float)) and not isinstance(v, bool) else None

    def check(v, s, p, depth=0):
        try:
            s = resolve_spec(s, contract)
        except ValueError as exc:
            return [p + " " + str(exc)]
        if s is False:
            return [p + " forbidden"]
        if s is True:
            return []
        if depth > 80:
            return [p + " recursion"]
        if notes is not None:
            for k in (
                s.keys() - KEYS - set("$schema $id title description default examples format".split())
            ):
                if "annotation:" + k not in notes:
                    notes.append("annotation:" + k)
        if v is None and s.get("nullable"):
            return []
        ts = aslist(s.get("type"))
        if ts and not any(
            t in TYPES
            and isinstance(v, TYPES[t])
            and not (isinstance(v, bool) and t in ("number", "integer"))
            for t in ts
        ):
            return [p + " type"]
        e = []
        if (
            "enum" in s
            and not any(json_eq(v, x) for x in arr(s["enum"]))
            or "const" in s
            and not json_eq(v, s["const"])
        ):
            e.append(p + " enum/const")
        for k in ("anyOf", "oneOf", "allOf"):
            if k in s:
                opts = arr(s[k])
                n = sum(not check(v, o, p, depth + 1) for o in opts)
                if not n or k == "oneOf" and n != 1 or k == "allOf" and n != len(opts):
                    e.append(p + " " + k)
        if "not" in s and not check(v, s["not"], p, depth + 1):
            e.append(p + " not")
        if "if" in s:
            branch = s.get("then") if not check(v, s["if"], p, depth + 1) else s.get("else")
            if branch is not None:
                e += check(v, branch, p, depth + 1)
        if isinstance(v, dict):
            props = obj(s.get("properties"))
            for k in arr(s.get("required")):
                if k not in v:
                    e.append(p + " missing " + str(k))
            for k, deps in obj(s.get("dependentRequired")).items():
                if k in v:
                    for dep in arr(deps):
                        if dep not in v:
                            e.append(p + " missing " + str(dep))
            patterns = obj(s.get("patternProperties"))
            for k, x in v.items():
                spec = props[k] if k in props else s.get("additionalProperties")
                e += check(x, spec, p + "." + k, depth + 1)
                for pat, sub in patterns.items():
                    try:
                        hit = re.search(pat, k)
                    except re.error:
                        e.append(p + " invalid pattern")
                        continue
                    if hit:
                        e += check(x, sub, p + "." + k, depth + 1)
                if "propertyNames" in s:
                    e += check(k, s["propertyNames"], p + "." + k, depth + 1)
            for k, sub in obj(s.get("dependentSchemas")).items():
                if k in v:
                    e += check(v, sub, p, depth + 1)
            if "unevaluatedProperties" in s:
                known = set(props)
                extra_subs = list(arr(s.get("allOf")))
                for dk, dsub in obj(s.get("dependentSchemas")).items():
                    if dk in v:
                        extra_subs.append(dsub)
                if "if" in s:
                    br = s.get("then") if not check(v, s["if"], p, depth + 1) else s.get("else")
                    if br is not None:
                        extra_subs.append(br)
                for b in extra_subs:
                    try:
                        bs = resolve_spec(b, contract)
                    except ValueError:
                        bs = {}
                    if isinstance(bs, dict):
                        known.update(obj(bs.get("properties")))
                for k, x in v.items():
                    if k in known:
                        continue
                    matched_pat = False
                    for pat in patterns:
                        try:
                            if re.search(pat, k):
                                matched_pat = True
                                break
                        except re.error:
                            pass
                    if not matched_pat:
                        e += check(x, s["unevaluatedProperties"], p + "." + k, depth + 1)
            lo, hi = bound(s, "minProperties"), bound(s, "maxProperties")
            if lo is not None and len(v) < lo or hi is not None and len(v) > hi:
                e.append(p + " bounds")
        if isinstance(v, list):
            prefix = arr(s.get("prefixItems"))
            for i, x in enumerate(v):
                spec = prefix[i] if i < len(prefix) else s.get("items")
                e += check(x, spec, p + f"[{i}]", depth + 1)
            if "contains" in s:
                n = sum(not check(x, s["contains"], p, depth + 1) for x in v)
                lo, hi = bound(s, "minContains"), bound(s, "maxContains")
                if n < (1 if lo is None else lo) or hi is not None and n > hi:
                    e.append(p + " contains")
            if s.get("uniqueItems") and len(set(map(signature, v))) != len(v):
                e.append(p + " duplicates")
        if isinstance(v, str) and s.get("pattern"):
            try:
                if not re.search(s["pattern"], v):
                    e.append(p + " pattern")
            except re.error:
                e.append(p + " invalid pattern")
        if isinstance(v, (str, list, int, float)):
            lo, hi = (
                ("minimum", "maximum")
                if isinstance(v, (float, int))
                else ("minItems", "maxItems") if isinstance(v, list) else ("minLength", "maxLength")
            )
            n = len(v) if isinstance(v, (str, list)) else v
            low, high = bound(s, lo), bound(s, hi)
            if low is not None and n < low or high is not None and n > high:
                e.append(p + " bounds")
        return e

    return check(value, contract, "$")


def status_values(spec, contract):
    try:
        spec = resolve_spec(spec, contract)
    except ValueError:
        return []
    if not isinstance(spec, dict):
        return []
    out = ([spec["const"]] if "const" in spec else []) + arr(spec.get("enum"))
    for k in ("anyOf", "oneOf", "allOf"):
        for option in arr(spec.get(k)):
            out += status_values(option, contract)
    return unique(out)


def effective_root(contract, value=None, depth=0):
    if depth > 16:
        return {}
    try:
        root = resolve_spec(contract, contract)
    except ValueError:
        return {}
    if not isinstance(root, dict):
        return {}
    props = dict(obj(root.get("properties")))
    closed = root.get("additionalProperties") is False
    for b in arr(root.get("allOf")):
        try:
            rb = resolve_spec(b, contract)
        except ValueError:
            continue
        sub = effective_root(rb, value, depth + 1)
        props.update(obj(sub.get("properties")))
        if sub.get("additionalProperties") is False:
            closed = True
    for k in ("oneOf", "anyOf"):
        opts = arr(root.get(k))
        if opts and isinstance(value, dict):
            best = None
            for o in opts:
                try:
                    ro = resolve_spec(o, contract)
                except ValueError:
                    continue
                if isinstance(ro, dict):
                    rp = obj(ro.get("properties"))
                    req = arr(ro.get("required"))
                    score = (
                        int(not validate_against_contract(value, ro)),
                        sum(1 for rk in req if rk in value),
                        sum(1 for pk in rp if pk in value),
                    )
                    if best is None or score > best[0]:
                        best = (score, ro)
            if best is not None:
                sub = effective_root(best[1], value, depth + 1)
                props.update(obj(sub.get("properties")))
                if sub.get("additionalProperties") is False:
                    closed = True
    out = dict(root)
    out["properties"] = props
    if closed:
        out["additionalProperties"] = False
    return out


def status_of(result, contract, partial):
    root = effective_root(contract, result)
    props = obj(root.get("properties"))
    if root.get("additionalProperties") is False and "status" not in props:
        return
    names = (
        (
            "partial",
            "incomplete",
            "limited",
            "needs_review",
            "pending",
            "failed",
            "error",
            "部分完成",
            "部分",
        )
        if partial
        else ("complete", "completed", "ok", "success", "done", "通过", "完成")
    )
    choices = status_values(props.get("status"), contract)
    current = result.get("status")
    if partial and current in choices and string(current).lower() in names:
        return
    pick = next((x for x in choices if string(x).lower() in names), None)
    if pick is None:
        pick = current if current in choices else choices[0] if choices else names[0]
    result["status"] = pick


def downgrade_result(result, errors, contract):
    original = copy.deepcopy(result)
    result = copy.deepcopy(result)
    status_of(result, contract, True)
    root = effective_root(contract, result)
    props = obj(root.get("properties"))
    closed = root.get("additionalProperties") is False
    text = "blocking_issues: " + "; ".join(str(v) for v in errors)
    for key in ("uncertainty", "change_records"):
        if closed and key not in props:
            continue
        spec = resolve_spec(props[key], contract) if key in props else {}
        spec = spec if isinstance(spec, dict) else {}
        ts = aslist(spec.get("type"))
        old = result.get(key)
        if isinstance(old, dict):
            if spec.get("additionalProperties") is False and "blocking_issues" not in obj(
                spec.get("properties")
            ):
                continue
            old["blocking_issues"] = errors
        elif isinstance(old, str):
            result[key] = (old + " " if old else "") + text
        elif isinstance(old, list) or not ts or "array" in ts:
            items = resolve_spec(spec.get("items"), contract)
            items = items if isinstance(items, dict) else {}
            its = aslist(items.get("type"))
            if "string" in its:
                entry = text
            elif not its or "object" in its:
                if items.get("additionalProperties") is False and "blocking_issues" not in obj(
                    items.get("properties")
                ):
                    continue
                entry = {"blocking_issues": errors}
            else:
                continue
            result[key] = aslist(old) + [entry]
        elif "string" in ts:
            result[key] = text
        elif "object" in ts:
            if spec.get("additionalProperties") is False and "blocking_issues" not in obj(
                spec.get("properties")
            ):
                continue
            result[key] = {"blocking_issues": errors}
    if not validate_against_contract(result, contract):
        return result
    fallback = copy.deepcopy(original)
    status_of(fallback, contract, True)
    if not validate_against_contract(fallback, contract):
        return fallback
    return original


downgrade = downgrade_result


PLACEHOLDER = re.compile(
    r"<<FILL:|\b(?:TODO|TBD|FIXME)\b|__FILL|待补充|待填写|\[PLACEHOLDER\]|lorem\s+ipsum", re.I
)
PLACEHOLDER_EXEMPT = {
    "quote",
    "source_value_or_quote",
    "human_confirmation_items",
    "unresolved_exceptions",
}


def placeholder_scan(value, exempt=PLACEHOLDER_EXEMPT):
    bad = []

    def visit(v, key):
        if key in exempt or str(key).endswith("_quote"):
            return
        if isinstance(v, str):
            m = PLACEHOLDER.search(v)
            if m:
                bad.append("placeholder:" + str(key or "text") + ":" + m[0].strip())
        elif isinstance(v, list):
            for x in v:
                visit(x, key)
        elif isinstance(v, dict):
            for k, x in v.items():
                visit(x, k)

    visit(value, "")
    return unique(bad)
