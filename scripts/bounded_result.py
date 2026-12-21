"""Two-tier bounded result serialization (<= 72,000 B) with lossless $O/_index/result_full.json archive."""

from __future__ import annotations

import copy
import json
from pathlib import Path
from typing import Any

from common import dump, obj, write
from harness_core.common_schema import deref, property_specs, prune_closed, schema_choices, validate_against_contract

MAX_RESULT_BYTES = 72_000
TARGET_RESULT_BYTES = 66_000
INDEX_RESULT_FULL = "_index/result_full.json"


def json_utf8_bytes(value: Any, compact: bool = False) -> int:
    text = (
        json.dumps(value, ensure_ascii=False, separators=(",", ":"), allow_nan=False) + "\n"
        if compact
        else dump(value)
    )
    return len(text.encode("utf-8"))


def _clip_str(val: Any, max_len: int = 180) -> Any:
    if not isinstance(val, str) or len(val) <= max_len:
        return val
    return val[: max(1, max_len - 1)].rstrip() + "…"


def _schema_min_items(schema: Any, key: str) -> int:
    mins = [0]
    for sp in property_specs(schema, key):
        d = deref(sp, schema)
        if isinstance(d, dict) and isinstance(d.get("minItems"), int):
            mins.append(d["minItems"])
    return max(mins)


def _prioritize_claims(claims: list[Any], cap: int) -> list[Any]:
    if len(claims) <= cap:
        return claims
    chosen: list[Any] = []
    seen_cats: set[str] = set()
    # Pass 1: preserve one claim per category first
    for c in claims:
        cat = str(c.get("category") or "") if isinstance(c, dict) else ""
        if cat and cat not in seen_cats:
            chosen.append(c)
            seen_cats.add(cat)
            if len(chosen) >= cap:
                return chosen
    # Pass 2: fill up to cap
    chosen_ids = {id(x) for x in chosen}
    for c in claims:
        if id(c) not in chosen_ids:
            chosen.append(c)
            if len(chosen) >= cap:
                break
    return chosen


def _prioritize_sources(sources: list[Any], cap: int) -> list[Any]:
    if len(sources) <= cap:
        return sources

    def rank(item: Any) -> tuple[int, str]:
        if isinstance(item, dict):
            role = str(item.get("role") or "")
            rel = str(item.get("relpath") or item.get("path") or "")
        else:
            role = ""
            rel = str(item)
        prio = 0 if rel.endswith((".tex", ".bib", ".cls", ".sty")) else (
            1 if role in ("control_meta", "source_prose_or_guide", "source_data_table") else 2
        )
        return (prio, rel)

    return sorted(sources, key=rank)[:cap]


def _prioritize_issues(issues: list[Any], cap: int) -> list[Any]:
    if len(issues) <= cap:
        return issues

    def rank(item: Any) -> tuple[int, str]:
        if isinstance(item, dict):
            sev = 0 if item.get("severity") == "blocking" else 1
            cat = str(item.get("category") or "")
            return (sev, cat)
        return (1, str(item))

    return sorted(issues, key=rank)[:cap]


def _trim_item_strings(item: Any, max_len: int, *, list_cap: int = 8, protect_short: bool = True) -> Any:
    if isinstance(item, str):
        return _clip_str(item, max_len)
    if isinstance(item, list):
        return [_trim_item_strings(x, max_len, list_cap=max(1, list_cap // 2), protect_short=protect_short) for x in item[:list_cap]]
    if isinstance(item, dict):
        out = {}
        for k, v in item.items():
            if protect_short and k in ("status", "id", "category", "compile_status") and isinstance(v, str) and len(v) <= 64:
                out[k] = v
            else:
                out[k] = _trim_item_strings(v, max_len, list_cap=list_cap, protect_short=protect_short)
        return out
    return item


def compact_result(
    result: dict[str, Any],
    schema: Any,
    *,
    max_bytes: int = MAX_RESULT_BYTES,
    target_bytes: int = TARGET_RESULT_BYTES,
) -> tuple[dict[str, Any], bool, bool]:
    """Return (bounded_result, compacted, use_compact_json) with 0 non-empty top-level arrays wiped."""
    if json_utf8_bytes(result, compact=False) <= max_bytes:
        return copy.deepcopy(result), False, False

    non_empty_lists = {k for k, v in result.items() if isinstance(v, list) and len(v) > 0}
    cur = copy.deepcopy(result)

    # Record compaction pointer only if schema allows it (prune_closed cleans closed schemas)
    cur["full_result_index"] = INDEX_RESULT_FULL
    cur["compaction_tier"] = "tier1_bounded"
    if isinstance(cur.get("uncertainty"), list):
        note = "Result compacted to <=72,000 B; full lossless payload archived at _index/result_full.json."
        if note not in cur["uncertainty"]:
            cur["uncertainty"] = [note, *cur["uncertainty"]]

    # Progressive salience capping without ever wiping a non-empty top-level list
    for cap_step in (
        (24, 16, 16, 16, 20),
        (14, 10, 10, 10, 12),
        (8, 6, 6, 6, 6),
        (6, 3, 3, 3, 3),
        (3, 2, 2, 2, 2),
        (1, 1, 1, 1, 1),
    ):
        c_cap, s_cap, f_cap, i_cap, g_cap = cap_step
        trial = copy.deepcopy(cur)

        # Compact nested diagnostic lists first
        sds = trial.get("static_diagnostics_summary")
        if isinstance(sds, dict) and isinstance(sds.get("issues"), list) and len(sds["issues"]) > i_cap:
            total = sds.get("total_issues", len(sds["issues"]))
            sds["issues"] = _prioritize_issues(sds["issues"], max(1, i_cap))
            sds["total_issues"] = total
        cs = trial.get("compile_summary")
        if isinstance(cs, dict) and isinstance(cs.get("root_causes"), list) and len(cs["root_causes"]) > i_cap:
            cs["root_causes"] = _prioritize_issues(cs["root_causes"], max(1, i_cap))

        for k, v in list(trial.items()):
            if not isinstance(v, list) or not v:
                continue
            floor = max(1, _schema_min_items(schema, k))
            if k == "claims":
                keep_n = max(floor, min(len(v), max(c_cap, min(6, len(v)))))
                trial[k] = _prioritize_claims(v, keep_n)
            elif k == "sources":
                keep_n = max(floor, min(len(v), s_cap))
                trial[k] = _prioritize_sources(v, keep_n)
            elif k in ("editable_source_files",):
                keep_n = max(floor, min(len(v), f_cap))
                trial[k] = v[:keep_n]
            else:
                keep_n = max(floor, min(len(v), g_cap))
                trial[k] = v[:keep_n]

        if schema:
            trial = prune_closed(trial, schema, schema)
        if json_utf8_bytes(trial, compact=False) <= target_bytes:
            return trial, True, False
        cur = trial

    # Recursive string/nested-dict/scalar clipping pass while preserving array non-emptiness
    for str_cap, l_cap, protect in (
        (180, 8, True),
        (100, 6, True),
        (64, 4, True),
        (36, 3, True),
        (20, 2, False),
        (10, 1, False),
    ):
        trial = copy.deepcopy(cur)
        for k, v in list(trial.items()):
            if k == "status":
                continue
            if isinstance(v, list) and v:
                floor = max(1, _schema_min_items(schema, k))
                cap_n = min(len(v), max(floor, 1)) if k != "claims" else min(len(v), max(floor, min(6, len(v))))
                trial[k] = [_trim_item_strings(x, str_cap, list_cap=l_cap, protect_short=protect) for x in v[:cap_n]]
            elif isinstance(v, dict):
                # Keep bounded scalar keys in wide dicts if needed when protect is False
                if not protect and len(v) > 20:
                    v = dict(list(v.items())[:20])
                trial[k] = _trim_item_strings(v, str_cap, list_cap=l_cap, protect_short=protect)
            elif isinstance(v, str) and len(v) > str_cap:
                if not (protect and k in ("case_id", "compile_status") and len(v) <= 64):
                    trial[k] = _clip_str(v, str_cap)
        if schema:
            trial = prune_closed(trial, schema, schema)
        if json_utf8_bytes(trial, compact=False) <= max_bytes:
            return trial, True, False
        if json_utf8_bytes(trial, compact=True) <= max_bytes:
            return trial, True, True
        cur = trial

    # Verify non-empty top-level lists preserved
    for k in non_empty_lists:
        if k in cur and isinstance(cur[k], list) and not cur[k] and result.get(k):
            cur[k] = [result[k][0]]

    use_compact = json_utf8_bytes(cur, compact=False) > max_bytes
    return cur, True, use_compact


def sync_bounded_result(
    output_dir: Path,
    full_result: dict[str, Any],
    candidate_result: dict[str, Any],
    schema: Any,
) -> tuple[dict[str, Any], bool]:
    """Write <=72,000 B $O/result.json and archive full payload to $O/_index/result_full.json if exceeded."""
    full_path = output_dir / INDEX_RESULT_FULL
    need_archive = (
        json_utf8_bytes(full_result, compact=False) > MAX_RESULT_BYTES
        or json_utf8_bytes(candidate_result, compact=False) > MAX_RESULT_BYTES
    )
    if need_archive:
        write(full_path, full_result)
    elif full_path.is_file():
        full_path.unlink(missing_ok=True)
        if full_path.parent.is_dir() and not any(full_path.parent.iterdir()):
            full_path.parent.rmdir()

    bounded, compacted, use_compact = compact_result(candidate_result, schema)
    if use_compact:
        write(
            output_dir / "result.json",
            json.dumps(bounded, ensure_ascii=False, separators=(",", ":"), allow_nan=False) + "\n",
        )
    else:
        write(output_dir / "result.json", bounded)
    return bounded, compacted
