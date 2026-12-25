#!/usr/bin/env python3
"""AIM Benchmark 0.14.0 — Fast Rust Binary Decoder & Decompiler via Zword.

Wraps `sai2fast/zword` (Apache-2.0) for fast whole-binary inspection, symbol/string
discovery, caller lookup, and clean byte-backed C pseudocode generation:
  aim-bench decode <binary or bundle> --out <dir> [--query X | --function X | --string X] [--max-decompile N] [--callers]
  aim-bench decode --raw <zword args...>

Verbal signal convention: agents running this engine for Dane announce
"We're going to decode this" so it is clear AIM Benchmark's Zword engine is active.
"""
import argparse
import hashlib
import json
import os
import shutil
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
BENCH_DIR = os.path.dirname(HERE)
AIM_ROOT = os.path.dirname(BENCH_DIR)
VERSION = "0.14.4"


def _exe_names():
    return ("zword.exe", "zword") if os.name == "nt" else ("zword",)


def find_zword():
    """Locate the installed zword binary across env, PATH, ~/.local/bin, Travel Kit, and AIM runtime."""
    env_bin = os.environ.get("ZWORD_BIN", "").strip()
    if env_bin and os.path.isfile(env_bin):
        return env_bin

    for nm in _exe_names():
        found = shutil.which(nm)
        if found:
            return found

    candidates = []
    home = os.path.expanduser("~")
    for base in (
        os.path.join(home, ".local", "bin"),
        os.path.join(home, "Downloads", "AIM-Travel-Kit", "bin"),
        os.path.join(home, "Library", "Application Support", "AIM Benchmark", "runtime"),
        os.path.join(AIM_ROOT, "runtime"),
    ):
        if not os.path.isdir(base):
            continue
        for nm in _exe_names():
            candidates.append(os.path.join(base, nm))
        try:
            for sub in sorted(os.listdir(base), reverse=True):
                if sub.startswith("zword-"):
                    for nm in _exe_names():
                        candidates.append(os.path.join(base, sub, nm))
        except OSError:
            pass

    for c in candidates:
        if os.path.isfile(c) and (os.name == "nt" or os.access(c, os.X_OK)):
            return c

    raise RuntimeError(
        "Zword binary not found. Install sai2fast/zword from https://github.com/sai2fast/zword/releases "
        "(place `zword` in ~/.local/bin or set ZWORD_BIN) and retry."
    )


def resolve_binary(target):
    """Resolve a direct executable or macOS .vst3/.component/.app bundle to its main binary."""
    p = os.path.abspath(os.path.expanduser(target))
    if os.path.isfile(p):
        return p
    mac = os.path.join(p, "Contents", "MacOS")
    if os.path.isdir(mac):
        stem = os.path.splitext(os.path.basename(p.rstrip("/\\")))[0]
        files = [
            os.path.join(mac, f)
            for f in sorted(os.listdir(mac))
            if os.path.isfile(os.path.join(mac, f)) and (os.name == "nt" or os.access(os.path.join(mac, f), os.X_OK))
        ]
        named = [fp for fp in files if os.path.basename(fp) == stem]
        if named or files:
            return (named or sorted(files, key=os.path.getsize, reverse=True))[0]
    raise FileNotFoundError(f"No executable binary found at: {target}")


def _sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def check_encryption(binary):
    """Best-effort Mach-O __TEXT,__text entropy check (macOS only; returns (encrypted, entropy))."""
    if os.name == "nt" or not (shutil.which("lipo") and shutil.which("otool")):
        return False, None
    try:
        sys.path.insert(0, HERE)
        import ghidra as G
        ent, _ = G.code_entropy(binary)
        if ent is not None:
            return bool(ent >= 7.5), round(float(ent), 3)
    except Exception:
        pass
    return False, None


def _run_zword(zbin, args, timeout_s=120):
    pr = subprocess.run([zbin] + args, capture_output=True, text=True, timeout=timeout_s)
    data = None
    out = (pr.stdout or "").strip()
    if out.startswith(("{", "[")):
        try:
            data = json.loads(out)
        except Exception:
            data = None
    return pr.returncode, out, (pr.stderr or "").strip(), data


def _extract_pseudocode(zbin, target_ref, fn_ref, store_dir, timeout_s=120):
    """Decompile one function via JSON (for status) and fallback to --text if needed."""
    rc, out, err, data = _run_zword(
        zbin, ["decompile", target_ref, str(fn_ref), "--store", store_dir], timeout_s=timeout_s
    )
    status = "unknown"
    code = ""
    addr = ""
    name = str(fn_ref)
    if isinstance(data, dict):
        status = str(data.get("status") or data.get("analysis_status") or ("ok" if rc == 0 else "error"))
        addr = str(data.get("address") or data.get("entry") or "")
        fn_obj = data.get("function") if isinstance(data.get("function"), dict) else {}
        name = str(data.get("name") or fn_obj.get("name") or name)
        if not err and isinstance(data.get("message"), str) and data.get("message"):
            err = data["message"]
        for k in ("pseudocode", "text", "c_code", "decompiled", "code"):
            v = data.get(k)
            if isinstance(v, str) and v.strip():
                code = v
                break
    if not code:
        rc2, out2, err2, _ = _run_zword(
            zbin, ["decompile", target_ref, str(fn_ref), "--text", "--store", store_dir], timeout_s=timeout_s
        )
        if rc2 == 0 and out2:
            code = out2
            if status == "unknown":
                status = "ok"
        elif rc != 0:
            code = ""
            err = err2 or err
            status = "error"
    return {
        "name": name,
        "address": addr,
        "status": status,
        "pseudocode": code,
        "error": err if (not code and rc != 0) else "",
    }


def decode_target(
    target,
    out_dir,
    query=None,
    function=None,
    string=None,
    max_decompile=8,
    include_callers=False,
    store_dir=None,
    timeout_s=120,
):
    zbin = find_zword()
    binary = resolve_binary(target)
    os.makedirs(out_dir, exist_ok=True)
    store = os.path.abspath(os.path.expanduser(store_dir or os.path.join(os.path.expanduser("~"), "zword", "store")))
    os.makedirs(store, mode=0o700, exist_ok=True)
    if os.name != "nt":
        try:
            os.chmod(store, 0o700)
        except OSError:
            pass

    _, ver_out, _, _ = _run_zword(zbin, ["--version"], timeout_s=30)
    zver = ver_out.splitlines()[0].strip() if ver_out else "zword"

    sh = _sha256(binary)
    encrypted, entropy = check_encryption(binary)

    _, _, _, insp_data = _run_zword(zbin, ["inspect", binary], timeout_s=timeout_s)
    prep_rc, _, prep_err, prep_data = _run_zword(
        zbin, ["prepare", binary, "--store", store, "--wait"], timeout_s=max(timeout_s, 180)
    )
    if not prep_err and isinstance(prep_data, dict) and prep_data.get("message") and prep_rc != 0:
        prep_err = str(prep_data["message"])
    binary_id = ""
    if isinstance(prep_data, dict):
        binary_id = str(prep_data.get("binary_id") or "")
    ref = binary_id or binary

    matches = []
    seen_keys = set()

    def _add_matches(raw_rows):
        if not isinstance(raw_rows, list):
            return
        for row in raw_rows:
            if not isinstance(row, dict):
                continue
            key = str(row.get("address") or row.get("name") or "")
            if key and key in seen_keys:
                continue
            if key:
                seen_keys.add(key)
            matches.append(row)

    if function:
        if function.lower().startswith("0x"):
            _, _, _, d_at = _run_zword(zbin, ["function-at", ref, function, "--store", store], timeout_s=timeout_s)
            if isinstance(d_at, dict):
                _add_matches([d_at.get("function") or d_at])
        else:
            _, _, _, d_fn = _run_zword(zbin, ["find-function", ref, function, "--store", store], timeout_s=timeout_s)
            if isinstance(d_fn, dict):
                _add_matches(d_fn.get("matches") or [])
            if not matches:
                _, _, _, d_fn2 = _run_zword(
                    zbin, ["find-function", ref, function, "--contains", "--ignore-case", "--store", store], timeout_s=timeout_s
                )
                if isinstance(d_fn2, dict):
                    _add_matches(d_fn2.get("matches") or [])
    elif query:
        _, _, _, d_q = _run_zword(
            zbin, ["find-function", ref, query, "--contains", "--ignore-case", "--store", store], timeout_s=timeout_s
        )
        if isinstance(d_q, dict):
            _add_matches(d_q.get("matches") or [])
    else:
        for term in ("processBlock", "process", "main", "tanh", "exp", "log10"):
            _, _, _, d_t = _run_zword(
                zbin, ["find-function", ref, term, "--contains", "--ignore-case", "--limit", "8", "--store", store], timeout_s=timeout_s
            )
            if isinstance(d_t, dict):
                _add_matches(d_t.get("matches") or [])

    strings_found = []
    if string:
        _, _, _, d_st = _run_zword(
            zbin, ["find-string", ref, string, "--ignore-case", "--store", store], timeout_s=timeout_s
        )
        if isinstance(d_st, dict):
            strings_found = d_st.get("matches") or d_st.get("strings") or [d_st]

    # Pick up to max_decompile code symbols to decompile
    targets_to_dec = []
    if function:
        targets_to_dec.append(function)
    for row in matches:
        if len(targets_to_dec) >= max_decompile:
            break
        if row.get("decompilable") is False:
            continue
        nm = str(row.get("name") or row.get("address") or "")
        if nm and nm not in targets_to_dec:
            targets_to_dec.append(nm)
    targets_to_dec = targets_to_dec[:max(0, int(max_decompile))]

    decompiled = []
    if not encrypted:
        for fn_ref in targets_to_dec:
            rec = _extract_pseudocode(zbin, ref, fn_ref, store, timeout_s=timeout_s)
            if include_callers:
                _, _, _, d_cal = _run_zword(
                    zbin, ["callers", ref, str(fn_ref), "--store", store], timeout_s=timeout_s
                )
                rec["callers"] = (d_cal.get("callers") if isinstance(d_cal, dict) else []) or []
            decompiled.append(rec)

    res = {
        "bench": VERSION,
        "engine": "zword",
        "zword_version": zver,
        "target": os.path.abspath(os.path.expanduser(target)),
        "binary": binary,
        "sha256": sh,
        "binary_id": binary_id,
        "store": store,
        "encrypted": encrypted,
        "entropy": entropy,
        "prepare_rc": prep_rc,
        "prepare_error": prep_err if prep_rc != 0 else "",
        "inspect": insp_data if insp_data is not None else {},
        "matches": matches,
        "strings": strings_found,
        "decompiled": decompiled,
    }

    out_json = os.path.join(out_dir, "decode.json")
    out_md = os.path.join(out_dir, "DECODE.md")
    json.dump(res, open(out_json, "w"), indent=2)

    lines = [
        f"# AIM Benchmark {VERSION} — Decode Report (Zword)",
        "",
        "> **We're going to decode this** using AIM Benchmark's **Zword** engine (`sai2fast/zword`).",
        "",
        f"- **Binary:** `{binary}`",
        f"- **SHA-256:** `{sh[:16]}...` | **Zword ID:** `{binary_id[:16] + '...' if binary_id else 'n/a'}`",
        f"- **Engine:** `{zver}` | **Store:** `{store}`",
        f"- **Encrypted check:** `{'YES (entropy ' + str(entropy) + ')' if encrypted else 'NO' + (' (entropy ' + str(entropy) + ')' if entropy is not None else '')}`",
        f"- **Matches found:** `{len(matches)}` | **Strings found:** `{len(strings_found)}` | **Decompiled:** `{len(decompiled)}`",
        "",
    ]
    if encrypted:
        lines += ["> **Note:** High code entropy (`>= 7.5`) indicates the binary is likely encrypted/packed on disk (e.g. copy protection).", ""]
    if matches:
        lines += ["## Matched Symbols", "| Name | Address | Kind | Decompilable |", "|---|---|---|---|"]
        for row in matches[:30]:
            lines.append(
                f"| `{row.get('name', '')}` | `{row.get('address', '')}` | `{row.get('kind', '')}` | `{row.get('decompilable', '')}` |"
            )
        lines.append("")
    if decompiled:
        lines.append("## Decompiled Functions")
        for rec in decompiled:
            hdr = f"### `{rec['name']}`"
            if rec.get("address"):
                hdr += f" (`{rec['address']}`)"
            hdr += f" — status: `{rec['status']}`"
            lines.append(hdr)
            if rec.get("callers"):
                lines.append(f"- Callers: `{len(rec['callers'])}`")
            if rec.get("pseudocode"):
                lines += ["```c", rec["pseudocode"].rstrip(), "```", ""]
            elif rec.get("error"):
                lines += [f"- Error: `{rec['error']}`", ""]
    open(out_md, "w").write("\n".join(lines) + "\n")
    return res


def main(argv):
    if argv and argv[0] == "--raw":
        zbin = find_zword()
        raw_args = argv[1:]
        store = os.path.join(os.path.expanduser("~"), "zword", "store")
        if raw_args and raw_args[0] not in ("inspect", "--version", "--help", "-h") and "--store" not in raw_args:
            os.makedirs(store, exist_ok=True)
            raw_args = raw_args + ["--store", store]
        return subprocess.run([zbin] + raw_args).returncode

    ap = argparse.ArgumentParser(
        prog="aim-bench decode",
        description=__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    ap.add_argument("target", help="Executable, library, or macOS .vst3/.component/.app bundle")
    ap.add_argument("--out", required=True, help="Output folder for decode.json and DECODE.md")
    ap.add_argument("--query", help="Substring search across function names")
    ap.add_argument("--function", help="Exact function name or 0x address to decompile")
    ap.add_argument("--string", help="Search string references inside the binary")
    ap.add_argument("--max-decompile", type=int, default=8, help="Max functions to decompile (default 8)")
    ap.add_argument("--callers", action="store_true", help="Also list callers for each decompiled function")
    ap.add_argument("--store", help="Optional Zword store directory (default: ~/zword/store)")
    ap.add_argument("--timeout", type=int, default=120, help="Per-command timeout in seconds (default 120)")
    a = ap.parse_args(argv)

    res = decode_target(
        a.target,
        a.out,
        query=a.query,
        function=a.function,
        string=a.string,
        max_decompile=a.max_decompile,
        include_callers=a.callers,
        store_dir=a.store,
        timeout_s=a.timeout,
    )
    print(
        f"[decode] We're going to decode this with Zword ({res['zword_version']}): "
        f"{os.path.basename(res['binary'])} | matches={len(res['matches'])} strings={len(res['strings'])} "
        f"decompiled={len(res['decompiled'])} encrypted={res['encrypted']}"
    )
    print(f"Report: {os.path.join(a.out, 'DECODE.md')}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
