#!/usr/bin/env python3
"""mochi - a helper kit that makes AI agents faster and cheaper on Claris ADK projects.

Run it from anywhere inside an ADK project (a folder with adk.json):

    python3 .mochi/mochi.py <command> [options]        (Windows: py .mochi\\mochi.py ...)

Session   start [TASK]          handoff, lessons and index status: read this first
          close                 refresh the index, run the tests, then hand off
          usage                 where this project's Claude Code tokens went
Index     index [--full]        build or refresh the schema index (only changed objects)
          show KIND NAME        readable view: script, layout, table, field, cf, relation, valuelist, to
          find TEXT [--live]    search the index (or the live file)
          refs NAME             what NAME uses
          impact NAME           what uses NAME, two levels deep
          check                 broken references and other issues
Changes   apply OPS.ndjson      dry run, apply, read back and re-index in one step
          lesson TEXT           add a lesson by hand
Tests     test SCRIPT | --all   run a script's test cases;  test --init SCRIPT  makes a cases file
Setup     install [--hooks] [--statusline] | uninstall | version

Add --full-output to any command to print everything. Any other command is passed to `adk`.
mochi never asks for or stores passwords: it signs in the way adk.json and the keychain
already do for ADK.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import time
from collections import Counter, defaultdict
from datetime import datetime
from pathlib import Path

VERSION = "0.1.0"
INDEX_VERSION = 1
HERE = Path(__file__).resolve().parent
KIT_NAME = ".mochi"
DEFAULTS = {
    "contextWarnTokens": 200000,
    "contextStopTokens": 350000,
    "maxOutputLines": 40,
    "showLines": 200,
    "lessonsShown": 15,
    "files": None,
    "dynamicPatterns": [],
}
DIRS = {"script": "scripts", "layout": "layouts", "table": "tables", "cf": "custom-functions",
        "relation": "relationships", "valuelist": "value-lists", "to": "occurrences"}
KIND_LABEL = {"script": "script", "layout": "layout", "table": "table", "field": "field", "cf": "function",
              "relation": "relation", "valuelist": "value list", "to": "occurrence", "dynamic": "run-time"}
FIELD_REF = re.compile(r"(\$\{[^}]*\}|[^\W\d][\w .]*?)::(\$\{[^}]*\}|[^\W\d]\w*)")
CALC_KEY = re.compile(r"calc|condition|formula|expression|tooltip|placeholder|url", re.I)
STEP_SKIP = {"step", "stepID", "uuid", "enabled", "id"}
SCAN_SKIP = {"step", "stepID", "uuid", "enabled", "name", "field", "script", "dataSource", "layout", "style"}
COMMENT_STEPS = {"#", "# (comment)"}
OPENERS = {"If", "Loop", "Else", "Else If"}
CLOSERS = {"End If", "End Loop", "Else", "Else If"}
READABLE = {"script", "layout", "customFunction", "valueList", "table", "tableOccurrence", "field",
            "privilegeSet", "theme", "relation"}
SIGN_IN_HINT = ("Check that FileMaker Pro has the file open (or its server is reachable), and that adk.json "
                "names its account with the password in the keychain (set up with `adk connect`). "
                "mochi never asks for passwords.")
HANDOFF_TEMPLATE = """Task: (what this session is for)

## Done
-

## Next step
-

## Open questions
-

## Watch out
-
"""

ROOT = Path.cwd()
KIT = ROOT / KIT_NAME
CFG: dict = dict(DEFAULTS)
FULL_OUTPUT = False
READ_ERRORS: list = []
_MANIFEST: dict | None = None


class MochiError(Exception):
    pass


# ----------------------------------------------------------------------------- basics
def die(msg: str, code: int = 2):
    raise MochiError(msg, code)


def find_root(start=None) -> Path:
    p = Path(start or Path.cwd()).resolve()
    for d in (p, *p.parents):
        if (d / "adk.json").is_file():
            return d
    die("no adk.json here or in any parent folder. Run mochi inside an ADK project.")


def setup(root: Path) -> None:
    global ROOT, KIT, CFG, _MANIFEST
    ROOT, KIT, _MANIFEST = root, root / KIT_NAME, None
    CFG = dict(DEFAULTS)
    cfg = KIT / "mochi.json"
    if cfg.is_file():
        try:
            CFG.update(json.loads(cfg.read_text(encoding="utf-8")))
        except json.JSONDecodeError as e:
            die(f".mochi/mochi.json is not valid JSON: {e}")


def state_dir() -> Path:
    d = KIT / ".state"
    d.mkdir(parents=True, exist_ok=True)
    return d


def relpath(p) -> str:
    try:
        return str(Path(p).resolve().relative_to(ROOT))
    except ValueError:
        return str(p)


def emit(lines: list, name: str, limit: int | None = None) -> None:
    """Print at most `limit` lines; keep the full output in .mochi/.state/last/<name>.txt."""
    limit = limit or CFG["maxOutputLines"]
    last = state_dir() / "last"
    last.mkdir(exist_ok=True)
    path = last / f"{name}.txt"
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    if FULL_OUTPUT or len(lines) <= limit:
        print("\n".join(lines))
    else:
        print("\n".join(lines[:limit]))
        print(f"... {len(lines) - limit} more lines in {relpath(path)} (or add --full-output)")


def tail(text: str, n: int = 15) -> str:
    return "\n".join((text or "").strip().splitlines()[-n:])


def short(s, n: int = 160) -> str:
    s = re.sub(r"\s+", " ", str(s)).strip()
    return s if len(s) <= n else s[: n - 1] + "…"


def flat_text(x) -> str:
    if isinstance(x, dict) and "text" in x:
        x = x["text"]
    if not isinstance(x, str):
        x = json.dumps(x, ensure_ascii=False, separators=(",", ":"))
    return x.replace("\r\n", " ⏎ ").replace("\r", " ⏎ ").replace("\n", " ⏎ ")


def now() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M")


def load_json(p, default):
    try:
        return json.loads(Path(p).read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return default


def save_json(p, data, indent: int = 1) -> None:
    Path(p).parent.mkdir(parents=True, exist_ok=True)
    Path(p).write_text(json.dumps(data, indent=indent, ensure_ascii=False) + "\n", encoding="utf-8")


def safe(name: str) -> str:
    s = re.sub(r'[\\/:*?"<>|\x00-\x1f]', "_", str(name)).strip(" .")
    return s[:120] or "_"


def strings_in(obj) -> list:
    if isinstance(obj, str):
        return [obj]
    if isinstance(obj, dict):
        return [s for v in obj.values() for s in strings_in(v)]
    if isinstance(obj, list):
        return [s for v in obj for s in strings_in(v)]
    return []


def fm_unquote(text) -> str | None:
    """The literal inside a calculation that is only a quoted string, else None."""
    text = str(text).strip()
    if len(text) < 2 or text[0] != '"' or text[-1] != '"':
        return None
    return re.sub(r"\\(.)", r"\1", text[1:-1])


# ----------------------------------------------------------------------------- ADK access
def tool_path(name: str) -> str:
    found = shutil.which(name)
    if found:
        return found
    cands = [Path.home() / "Library" / "Application Support" / "ADK" / "bin" / name]
    if os.environ.get("LOCALAPPDATA"):
        cands.append(Path(os.environ["LOCALAPPDATA"]) / "ADK" / "bin" / f"{name}.exe")
    for c in cands:
        if c.exists():
            return str(c)
    die(f"can't find the `{name}` command. Install Claris ADK, or add its bin folder to PATH.")


def manifest() -> dict:
    global _MANIFEST
    if _MANIFEST is None:
        try:
            _MANIFEST = json.loads((ROOT / "adk.json").read_text(encoding="utf-8"))
        except json.JSONDecodeError as e:
            die(f"adk.json is not valid JSON: {e}")
    return _MANIFEST


def file_keys(only: str | None = None) -> list:
    files = manifest().get("files") or {}
    keys = list(files)
    if CFG.get("files"):
        keys = [k for k in keys if k in CFG["files"]]
    if only:
        if only not in files:
            die(f"adk.json has no file named {only!r}. Files: {', '.join(files) or 'none'}")
        keys = [only]
    if not keys:
        die("adk.json lists no files. Connect one with `adk connect`.")
    return keys


def default_file(given: str | None) -> str:
    if given:
        return file_keys(given)[0]
    keys = file_keys()
    if len(keys) == 1:
        return keys[0]
    die(f"this project has several files; add --file with one of: {', '.join(keys)}")


def fm_cli(key: str) -> list:
    files = manifest()["files"]
    spec = files[key]
    src = files.get(spec.get("credentialsFrom")) or {}
    user = spec.get("username") or src.get("username")
    args = [tool_path("filemaker"), f"--file={spec['target']}"]
    if user:
        args.append(f"--username={user}")
    args += ["--keychain", "--no-prompt"]
    if spec.get("credentialsFrom"):
        args.append(f"--credentials-from={src.get('target', spec['credentialsFrom'])}")
    return args


def run_ops(key: str, ops: list, dry_run: bool = False):
    """Send ops to the `filemaker` CLI as one batch. Returns (result lines, stderr)."""
    tmp = state_dir() / f"ops-{os.getpid()}.ndjson"
    tmp.write_text("".join(json.dumps(o, ensure_ascii=False) + "\n" for o in ops), encoding="utf-8")
    cmd = fm_cli(key) + ["--timeout=0"] + (["--dry-run"] if dry_run else []) + [str(tmp)]
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", cwd=ROOT)
    finally:
        try:
            tmp.unlink()
        except OSError:
            pass
    out = []
    for line in proc.stdout.splitlines():
        line = line.strip()
        if not line.startswith("{"):
            continue
        try:
            d = json.loads(line)
        except json.JSONDecodeError:
            continue
        if "op" in d and "status" in d:
            out.append(d)
    return out, proc.stderr


def err_msg(r) -> str:
    if not isinstance(r, dict):
        return str(r)
    e = r.get("error")
    if isinstance(e, dict):
        return str(e.get("message") or e)
    return str(e or r.get("message") or r)


def read_batch(key: str, ops: list) -> list:
    """Run read ops; return each result, or None where that read failed (noted in READ_ERRORS)."""
    if not ops:
        return []
    res, err = run_ops(key, ops)
    if len(res) != len(ops):
        die(f"FileMaker answered {len(res)} of {len(ops)} reads for {key}.\n{tail(err)}\n{SIGN_IN_HINT}")
    out = []
    for o, r in zip(ops, res):
        if r.get("status") == "ok":
            out.append(r.get("result"))
        else:
            READ_ERRORS.append(f"{key}: {o.get('op')} {o.get('name') or o.get('id') or o.get('table') or ''}: {short(err_msg(r), 140)}")
            out.append(None)
    return out


# ----------------------------------------------------------------------------- reading the file
def flat_items(result, want=None) -> list:
    out = []

    def walk(items, folder):
        for i in items or []:
            if not isinstance(i, dict):
                continue
            if i.get("type") == "folder":
                walk(i.get("items"), f"{folder}/{i.get('name', '')}".strip("/"))
            elif want is None or i.get("type") == want:
                j = dict(i)
                j.setdefault("folder", folder)
                out.append(j)

    walk((result or {}).get("items") if isinstance(result, dict) else None, "")
    return out


def sig_of(item: dict):
    lm = item.get("lastModified")
    return json.dumps(lm, sort_keys=True) if lm else None


def fetch_file(key: str, cache: dict, full: bool) -> int:
    """Refresh cache[key] from the live file, describing only objects whose lastModified changed."""
    lm = {"lastModified": True}
    lst = [{"op": "read:script", **lm}, {"op": "read:layout", **lm},
           {"op": "read:customFunction", "flatten": True, **lm}, {"op": "read:tableOccurrence"},
           {"op": "read:table"}, {"op": "read:relation"}, {"op": "read:valueList"}]
    n0 = len(READ_ERRORS)
    lists = read_batch(key, lst)
    retry = [i for i in range(3) if lists[i] is None]
    if retry:  # an ADK version without lastModified: read plainly and describe everything
        del READ_ERRORS[n0:n0 + len(retry)]  # the retried reads come first in the batch
        again = read_batch(key, [{k: v for k, v in lst[i].items() if k != "lastModified"} for i in retry])
        for i, r in zip(retry, again):
            lists[i] = r
    scripts = flat_items(lists[0], "script")
    layouts = flat_items(lists[1], "layout")
    cfs = flat_items(lists[2], "customFunction")
    tos = ((lists[3] or {}).get("items") or []) if isinstance(lists[3], dict) else []
    tables = ((lists[4] or {}).get("items") or []) if isinstance(lists[4], dict) else []
    relations = ((lists[5] or {}).get("items") or []) if isinstance(lists[5], dict) else []
    valuelists = ((lists[6] or {}).get("items") or []) if isinstance(lists[6], dict) else []

    old = cache.get(key) or {}
    new = {"script": {}, "layout": {}, "cf": {}, "field": {}}
    plan = []
    for kind, items, mk in (("script", scripts, lambda i: {"op": "read:script", "id": i["id"]}),
                            ("layout", layouts, lambda i: {"op": "read:layout", "id": i["id"], "detail": True}),
                            ("cf", cfs, lambda i: {"op": "read:customFunction", "id": i["id"]})):
        for it in items:
            if "id" not in it:
                continue
            iid, sig = str(it["id"]), sig_of(it)
            prev = (old.get(kind) or {}).get(iid)
            if not full and sig and prev and prev.get("sig") == sig:
                new[kind][iid] = prev
            else:
                plan.append((kind, iid, sig, mk(it), it.get("folder", "")))
    rel_ops = [{"op": "read:relation", "id": r["id"]} for r in relations if "id" in r]
    fl_ops = [{"op": "read:field", "table": t["name"], **lm} for t in tables if "name" in t]
    res = read_batch(key, [p[3] for p in plan] + rel_ops + fl_ops)
    for (kind, iid, sig, _, folder), d in zip(plan, res):
        if isinstance(d, dict):
            d.setdefault("folder", folder)
            new[kind][iid] = {"sig": sig, "data": d}
    rels = [d for d in res[len(plan):len(plan) + len(rel_ops)] if isinstance(d, dict)]
    flists = list(res[len(plan) + len(rel_ops):])
    bad = [i for i, d in enumerate(flists) if d is None]
    if bad:
        del READ_ERRORS[-len(bad):]
        again = read_batch(key, [{"op": "read:field", "table": fl_ops[i]["table"]} for i in bad])
        for i, d in zip(bad, again):
            flists[i] = d
    fplan = []
    for op, fl in zip(fl_ops, flists):
        for f in ((fl or {}).get("items") or []) if isinstance(fl, dict) else []:
            if "id" not in f:
                continue
            fid, sig = f"{op['table']}\x1f{f['id']}", sig_of(f)
            prev = (old.get("field") or {}).get(fid)
            if not full and sig and prev and prev.get("sig") == sig:
                new["field"][fid] = prev
            else:
                fplan.append((fid, sig, {"op": "read:field", "table": op["table"], "id": f["id"]}))
    fres = read_batch(key, [p[2] for p in fplan]) if fplan else []
    for (fid, sig, _), d in zip(fplan, fres):
        if isinstance(d, dict):
            new["field"][fid] = {"sig": sig, "data": d}
    new.update({"tos": tos, "tables": [t["name"] for t in tables if "name" in t], "relations": rels,
                "valuelists": valuelists, "read": now()})
    cache[key] = new
    return len(plan) + len(fplan)


def assemble(key: str, c: dict) -> dict:
    fields = defaultdict(dict)
    for t in c.get("tables", []):
        fields[t]
    for fid, v in (c.get("field") or {}).items():
        fields[fid.split("\x1f", 1)[0]][v["data"].get("name", fid)] = v["data"]
    return {"key": key, "scripts": [v["data"] for v in (c.get("script") or {}).values()],
            "layouts": [v["data"] for v in (c.get("layout") or {}).values()],
            "cfs": [v["data"] for v in (c.get("cf") or {}).values()],
            "relations": c.get("relations", []), "tos": c.get("tos", []), "tables": c.get("tables", []),
            "fields": dict(fields), "valuelists": c.get("valuelists", [])}


# ----------------------------------------------------------------------------- the graph
def lay_to(lay: dict):
    t = lay.get("tableOccurrence")
    return t.get("name") if isinstance(t, dict) else t


def rel_name(r: dict) -> str:
    return f"{(r.get('left') or {}).get('name', '?')} = {(r.get('right') or {}).get('name', '?')}"


def unwrap(name: str) -> str:
    return name[2:-1] if name.startswith("${") and name.endswith("}") else name


def build_graph(files: dict) -> dict:
    nodes, edges, issues = {}, set(), []
    targets = {k: re.sub(r"\.fmp12$", "", str(v.get("target", "")).rstrip("/").split("/")[-1])
               for k, v in (manifest().get("files") or {}).items()}

    def node(kind, file, name, **info):
        nid = f"{kind}:{file}:{name}"
        nodes.setdefault(nid, {"id": nid, "kind": kind, "file": file, "name": name}).update(info)
        return nid

    def edge(a, b, kind):
        if a != b:
            edges.add((a, b, kind))

    def issue(level, where, text):
        issues.append({"level": level, "where": where, "text": text})

    def ds_key(ds, here):
        if not ds:
            return here
        if ds in files:
            return ds
        for k, t in targets.items():
            if t == ds:
                return k
        return ds

    try:
        dyn = [dict(p, rx=re.compile(p["regex"])) for p in (CFG.get("dynamicPatterns") or [])]
    except (re.error, KeyError, TypeError) as e:
        die(f"a dynamicPatterns entry in .mochi/mochi.json is not valid: {e}")

    to_table, base_fields, names, cf_re = {}, {}, {}, {}
    for key, f in files.items():
        for t, flds in f["fields"].items():
            base_fields[(key, t)] = flds
    for key, f in files.items():
        to_table[key] = {}
        for to in f["tos"]:
            tb = to.get("table") if isinstance(to.get("table"), dict) else {"name": to.get("table")}
            ds = ds_key(tb.get("dataSource"), key)
            to_table[key][to["name"]] = (ds, tb.get("name"))
            node("to", key, to["name"], table=tb.get("name"), dataSource=ds)
            if tb.get("name"):
                edge(f"to:{key}:{to['name']}", node("table", ds, tb["name"]), "based-on-table")
        names[key] = {"script": {s.get("name") for s in f["scripts"]}, "layout": {lay.get("name") for lay in f["layouts"]},
                      "cf": {c.get("name") for c in f["cfs"] if c.get("name")}}
        cfn = sorted(names[key]["cf"], key=len, reverse=True)
        cf_re[key] = re.compile(r"(?<![\w$])(" + "|".join(map(re.escape, cfn)) + r")\s*\(") if cfn else None

    def field_ref(src, key, to, fld, where, kind="reads-field"):
        tgt = to_table.get(key, {}).get(to)
        if not tgt:
            return False
        ds, table = tgt
        edge(src, f"to:{key}:{to}", "uses-occurrence")
        edge(src, node("field", ds, f"{table}::{fld}"), kind)
        known = base_fields.get((ds, table))
        if known is not None and fld not in known:
            issue("error", where, f"refers to {to}::{fld}, but table {table} has no field {fld}")
        return True

    def scan_calc(src, key, text, where):
        if not isinstance(text, str) or not text:
            return
        if "::" in text:
            for m in FIELD_REF.finditer(text):
                raw, fld = m.group(1), unwrap(m.group(2))
                cands = [unwrap(raw)] if raw.startswith("${") else [" ".join(raw.split(" ")[i:]) for i in range(len(raw.split(" ")))]
                for to in cands:
                    if to in to_table.get(key, {}):
                        field_ref(src, key, to, fld, where)
                        break
        if cf_re.get(key):
            for name in set(cf_re[key].findall(text)):
                edge(src, f"cf:{key}:{name}", "uses-cf")
        for p in dyn:
            for hit in p["rx"].findall(text):
                name = hit[0] if isinstance(hit, tuple) else hit
                kind = p.get("kind", "script")
                edge(src, node(kind, key, name), "named-in-text")
                if kind in ("script", "layout") and name not in names[key][kind]:
                    issue("warning", where, f"names {kind} \"{name}\" ({p.get('label', 'pattern')}), which does not exist")

    def dynamic(src, key, owner, text, what, where):
        did = node("dynamic", key, f"{owner} › {short(text, 60)}")
        edge(src, did, "chooses-at-run-time")
        issue("info", where, f"chooses a {what} by calculation at run time ({short(text, 80)}): check it by hand")

    for key, f in files.items():
        for c in f["cfs"]:
            node("cf", key, c.get("name"), folder=c.get("folder", ""))
        for s in f["scripts"]:
            node("script", key, s.get("name"), folder=s.get("folder", ""), steps=len(s.get("body") or []))
        for lay in f["layouts"]:
            node("layout", key, lay.get("name"), folder=lay.get("folder", ""), occurrence=lay_to(lay))
        for t, flds in f["fields"].items():
            node("table", key, t, fields=len(flds))
            for n, d in flds.items():
                node("field", key, f"{t}::{n}", type=d.get("type"))
        for v in f["valuelists"]:
            node("valuelist", key, v.get("name", "?"))

    for key, f in files.items():
        for c in f["cfs"]:
            scan_calc(f"cf:{key}:{c.get('name')}", key, str(c.get("body") or c.get("calculation") or ""), f"custom function {c.get('name')}")
        for t, flds in f["fields"].items():
            for n, d in flds.items():
                src, where = f"field:{key}:{t}::{n}", f"field {t}::{n}"
                texts = [s for k, v in (d.get("options") or {}).items() if k != "displayNames" for s in strings_in(v)]
                texts += strings_in(d.get("calculation")) if d.get("calculation") else []
                for text in texts:
                    scan_calc(src, key, text, where)
        for r in f["relations"]:
            lt, rt = (r.get("left") or {}).get("name"), (r.get("right") or {}).get("name")
            rid = node("relation", key, rel_name(r))
            for side in (lt, rt):
                if side:
                    edge(rid, f"to:{key}:{side}", "joins")
            for p in r.get("predicates") or []:
                for to, fk in ((lt, "leftField"), (rt, "rightField")):
                    if p.get(fk):
                        field_ref(rid, key, to, p[fk], f"relationship {rel_name(r)}", "key-field")
        for lay in f["layouts"]:
            src, where = f"layout:{key}:{lay.get('name')}", f"layout {lay.get('name')}"
            if lay_to(lay):
                edge(src, f"to:{key}:{lay_to(lay)}", "based-on")

            def walk(o):
                if isinstance(o, list):
                    for v in o:
                        walk(v)
                    return
                if not isinstance(o, dict):
                    return
                fld = o.get("field")
                fname = fld.get("name") if isinstance(fld, dict) else fld if isinstance(fld, str) else None
                if fname and "::" in fname:
                    t, n = fname.split("::", 1)
                    if not field_ref(src, key, t, n, where, "shows-field"):
                        issue("warning", where, f"shows {fname}, but occurrence {t} was not found")
                sc = o.get("script")
                if isinstance(sc, str) and sc:
                    ds = ds_key(o.get("dataSource"), key)
                    edge(src, f"script:{ds}:{sc}", "runs-script")
                    if ds in names and sc not in names[ds]["script"]:
                        issue("error", where, f"runs missing script {sc}")
                vl = o.get("valueList")
                vname = vl.get("name") if isinstance(vl, dict) else vl if isinstance(vl, str) else None
                if vname:
                    edge(src, f"valuelist:{key}:{vname}", "uses-valuelist")
                for k, v in o.items():
                    if isinstance(v, str) and CALC_KEY.search(k):
                        scan_calc(src, key, v, where)
                    elif isinstance(v, (dict, list)):
                        walk(v)

            walk(lay.get("contents"))
        for s in f["scripts"]:
            name = s.get("name")
            src, where = f"script:{key}:{name}", f"script {name}"
            for st in s.get("body") or []:
                kind = str(st.get("step", ""))
                if kind in COMMENT_STEPS:
                    continue
                sc = st.get("script")
                if isinstance(sc, str) and sc:
                    ds = ds_key(st.get("dataSource"), key)
                    edge(src, f"script:{ds}:{sc}", "calls")
                    if ds in names and sc not in names[ds]["script"]:
                        issue("error", where, f"calls missing script {sc}" + (f" in {ds}" if ds != key else ""))
                elif isinstance(st.get("scriptName"), str):
                    lit = fm_unquote(st["scriptName"])
                    if lit:
                        edge(src, f"script:{key}:{lit}", "calls")
                        if lit not in names[key]["script"]:
                            issue("error", where, f"calls missing script {lit}")
                    else:
                        dynamic(src, key, name, st["scriptName"], "script", where)
                lay = st.get("layout")
                if isinstance(lay, str) and lay:
                    if lay in names[key]["layout"]:
                        edge(src, f"layout:{key}:{lay}", "uses-layout")
                    elif not lay.startswith("<"):
                        issue("warning", where, f"uses layout \"{lay}\", which does not exist")
                for ck in ("layoutName", "layoutByCalculation"):
                    if isinstance(st.get(ck), str):
                        lit = fm_unquote(st[ck])
                        if lit:
                            edge(src, f"layout:{key}:{lit}", "uses-layout")
                            if lit not in names[key]["layout"]:
                                issue("warning", where, f"goes to layout \"{lit}\", which does not exist")
                        else:
                            dynamic(src, key, name, st[ck], "layout", where)
                fld = st.get("field")
                if isinstance(fld, str) and "::" in fld:
                    t, n = fld.split("::", 1)
                    writes = kind.startswith("Set Field") or kind.startswith("Insert")
                    field_ref(src, key, t, n, where, "writes-field" if writes else "uses-field")
                if kind.startswith("Set Field By Name") or kind.startswith("Set Field by Name"):
                    issue("info", where, "uses Set Field By Name: the field is chosen at run time, check it by hand")
                for k, v in st.items():
                    if k not in SCAN_SKIP:
                        for text in strings_in(v):
                            scan_calc(src, key, text, where)

    return {"generated": now(), "version": INDEX_VERSION, "files": list(files),
            "toMap": {k: {to: list(v) for to, v in m.items()} for k, m in to_table.items()},
            "nodes": nodes, "edges": sorted(edges), "issues": issues}


# ----------------------------------------------------------------------------- readable views
def fmt_val(v) -> str:
    return flat_text(v) if isinstance(v, str) else json.dumps(v, ensure_ascii=False, separators=(",", ":"))


def render_script(s: dict, key: str) -> str:
    body = s.get("body") or []
    out = [f"# Script: {s.get('name')}", f"File: {key} · Folder: {s.get('folder') or '-'} · {len(body)} steps", ""]
    depth = 0
    for n, st in enumerate(body, 1):
        kind = str(st.get("step", "?"))
        if kind in CLOSERS:
            depth = max(0, depth - 1)
        if kind in COMMENT_STEPS:
            line = "# " + flat_text(st.get("text", ""))
        else:
            opts = [f"{k}: {fmt_val(v)}" for k, v in st.items() if k not in STEP_SKIP]
            line = kind + (f" [ {' ; '.join(opts)} ]" if opts else "")
        out.append(f"{n:>4}  {'    ' * depth}{'// ' if st.get('enabled') is False else ''}{line}")
        if kind in OPENERS:
            depth += 1
    return "\n".join(out) + "\n"


def render_layout(lay: dict, key: str) -> str:
    out = [f"# Layout: {lay.get('name')}",
           f"File: {key} · Folder: {lay.get('folder') or '-'} · Shows records from: {lay_to(lay) or '-'}", ""]

    def walk(o, depth):
        if isinstance(o, list):
            for v in o:
                walk(v, depth)
            return
        if not isinstance(o, dict):
            return
        bits = []
        kind = o.get("type") or o.get("objectType")
        if isinstance(kind, str):
            bits.append(kind)
        if isinstance(o.get("name"), str) and o["name"] and kind:
            bits.append(f'"{o["name"]}"')
        fld = o.get("field")
        fname = fld.get("name") if isinstance(fld, dict) else fld if isinstance(fld, str) else None
        if fname:
            bits.append(f"field {fname}")
        act = o.get("action")
        if isinstance(act, dict) and isinstance(act.get("script"), str):
            bits.append(f"runs script {act['script']}")
        elif isinstance(o.get("script"), str) and kind:
            bits.append(f"script {o['script']}")
        if isinstance(o.get("text"), str) and kind:
            bits.append(f'text "{short(o["text"], 60)}"')
        for k, v in o.items():
            if isinstance(v, str) and CALC_KEY.search(k):
                bits.append(f"{k}: {short(flat_text(v), 120)}")
        printed = bool(bits) and bool(kind or fname)
        if printed:
            out.append("  " * depth + "- " + " · ".join(bits))
        for k, v in o.items():
            if isinstance(v, (dict, list)) and k not in ("field", "action"):
                walk(v, depth + 1 if printed else depth)

    walk(lay.get("contents"), 0)
    if len(out) == 3:
        out.append("(ADK returned no objects for this layout)")
    return "\n".join(out) + "\n"


def render_table(t: str, flds: dict, key: str) -> str:
    out = [f"# Table: {t}", f"File: {key} · {len(flds)} fields", ""]
    for name, d in flds.items():
        out.append(f"## {name}")
        bits = [str(d.get("type", "?"))] + ([str(d["fieldType"])] if d.get("fieldType") else [])
        out.append("type: " + " · ".join(bits))
        if d.get("calculation"):
            out.append("calculation: " + flat_text(d["calculation"]))
        if d.get("options"):
            out.append("options: " + short(json.dumps(d["options"], ensure_ascii=False, separators=(",", ":")), 800))
        if d.get("comment"):
            out.append("comment: " + flat_text(d["comment"]))
        out.append("")
    return "\n".join(out) + "\n"


def render_cf(c: dict, key: str) -> str:
    params = c.get("parameters")
    if isinstance(params, list) and params:
        pn = [p.get("name", "?") if isinstance(p, dict) else str(p) for p in params]
        sig = f"{c.get('name')} ( {' ; '.join(pn)} )"
    else:
        sig = str(c.get("name"))
    body = c.get("body") or c.get("calculation") or ""
    return f"# Custom function: {sig}\nFile: {key} · Folder: {c.get('folder') or '-'}\n\n{flat_text(body).replace(' ⏎ ', chr(10))}\n"


def render_relation(r: dict, key: str) -> str:
    lt, rt = (r.get("left") or {}).get("name"), (r.get("right") or {}).get("name")
    out = [f"# Relationship: {rel_name(r)}", f"File: {key}", ""]
    for p in r.get("predicates") or []:
        out.append(f"- {lt}::{p.get('leftField')} {p.get('operator', '=')} {rt}::{p.get('rightField')}")
    rest = {k: v for k, v in r.items() if k not in ("left", "right", "predicates", "id")}
    if rest:
        out.append("options: " + short(json.dumps(rest, ensure_ascii=False, separators=(",", ":")), 600))
    return "\n".join(out) + "\n"


def render_to(to: dict, key: str) -> str:
    tb = to.get("table") if isinstance(to.get("table"), dict) else {"name": to.get("table")}
    return (f"# Table occurrence: {to.get('name')}\nFile: {key} · Base table: {tb.get('name')} · "
            f"Data source: {tb.get('dataSource') or 'this file'}\n")


def render_vl(v: dict, key: str) -> str:
    rest = {k: x for k, x in v.items() if k not in ("name", "id")}
    return f"# Value list: {v.get('name')}\nFile: {key}\n\n{short(json.dumps(rest, ensure_ascii=False, separators=(',', ':')), 2000)}\n"


def write_index(files: dict, g: dict) -> None:
    idx = KIT / "index"
    objects = []
    for key, f in files.items():
        base = idx / "files" / safe(key)
        if base.exists():
            shutil.rmtree(base)
        used = defaultdict(set)

        def put(kind, name, text):
            d = base / DIRS[kind]
            d.mkdir(parents=True, exist_ok=True)
            fn = safe(name)
            if fn.lower() in used[kind]:
                fn = f"{fn}~{len(used[kind])}"
            used[kind].add(fn.lower())
            p = d / f"{fn}.md"
            p.write_text(text, encoding="utf-8")
            objects.append({"kind": kind, "file": key, "name": name, "path": relpath(p)})

        for s in f["scripts"]:
            put("script", s.get("name", "?"), render_script(s, key))
        for lay in f["layouts"]:
            put("layout", lay.get("name", "?"), render_layout(lay, key))
        for c in f["cfs"]:
            put("cf", c.get("name", "?"), render_cf(c, key))
        for t in f["tables"]:
            put("table", t, render_table(t, f["fields"].get(t, {}), key))
        for r in f["relations"]:
            put("relation", rel_name(r), render_relation(r, key))
        for to in f["tos"]:
            put("to", to.get("name", "?"), render_to(to, key))
        for v in f["valuelists"]:
            put("valuelist", v.get("name", "?"), render_vl(v, key))
    save_json(idx / "objects.json", objects)
    save_json(idx / "graph.json", g)
    out = [f"# mochi index map, built {g['generated']}",
           "Search it with `mochi find`; on a large solution don't read this file whole.", ""]
    for key, f in files.items():
        nf = sum(len(v) for v in f["fields"].values())
        out += [f"## {key}", f"{len(f['scripts'])} scripts · {len(f['layouts'])} layouts · {len(f['tables'])} tables "
                f"({nf} fields) · {len(f['tos'])} occurrences · {len(f['relations'])} relationships · "
                f"{len(f['cfs'])} custom functions · {len(f['valuelists'])} value lists"]
        for title, items in (("Scripts", f["scripts"]), ("Layouts", f["layouts"]), ("Custom functions", f["cfs"])):
            if items:
                by = defaultdict(list)
                for it in items:
                    by[it.get("folder") or "(top level)"].append(str(it.get("name")))
                out.append(f"### {title}")
                out += [f"- {folder}: " + "; ".join(sorted(by[folder])) for folder in sorted(by)]
        if f["tables"]:
            out += ["### Tables", "; ".join(f"{t} ({len(f['fields'].get(t, {}))})" for t in sorted(f["tables"]))]
        if f["tos"]:
            out += ["### Table occurrences", "; ".join(sorted(str(t.get("name")) for t in f["tos"]))]
        out.append("")
    (idx / "map.md").write_text("\n".join(out) + "\n", encoding="utf-8")


def refresh_index(only: str | None, full: bool) -> tuple:
    cache_p = KIT / "index" / "cache.json"
    cache = {} if full else load_json(cache_p, {})
    if cache.get("_version") != INDEX_VERSION:
        cache = {"_version": INDEX_VERSION}
    reread, files = {}, {}
    wanted = file_keys(only) if only else file_keys()
    for key in file_keys():
        if key in wanted:
            reread[key] = fetch_file(key, cache, full)
        if key in cache:
            files[key] = assemble(key, cache[key])
    g = build_graph(files)
    write_index(files, g)
    save_json(cache_p, cache, indent=None)
    return files, g, reread


def load_graph() -> dict:
    g = load_json(KIT / "index" / "graph.json", None)
    if not g:
        die("no index yet. Run `mochi index` first (FileMaker Pro must have the files open).", 1)
    return g


# ----------------------------------------------------------------------------- commands: index
def cmd_index(a) -> int:
    t0 = time.time()
    files, g, reread = refresh_index(a.file, a.full)
    lines = []
    for key, f in files.items():
        nf = sum(len(v) for v in f["fields"].values())
        note = f" · re-read {reread[key]} changed objects" if key in reread else " · from cache"
        lines.append(f"{key}: {len(f['scripts'])} scripts · {len(f['layouts'])} layouts · {len(f['tables'])} tables "
                     f"({nf} fields) · {len(f['tos'])} occurrences · {len(f['relations'])} relationships · "
                     f"{len(f['cfs'])} custom functions · {len(f['valuelists'])} value lists{note}")
    c = Counter(i["level"] for i in g["issues"])
    lines.append(f"Index: {len(g['nodes'])} objects, {len(g['edges'])} links, {c['error']} errors, "
                 f"{c['warning']} warnings, {c['info']} notes ({time.time() - t0:.1f}s). See `mochi check`.")
    if READ_ERRORS:
        lines.append(f"{len(READ_ERRORS)} reads failed and were skipped:")
        lines += [f"  {e}" for e in READ_ERRORS]
    emit(lines, "index")
    return 0


def resolve(name: str, g: dict) -> list:
    kind = None
    m = re.match(r"^(script|layout|field|cf|relation|valuelist|to|table):(.+)$", name)
    if m:
        kind, name = m.group(1), m.group(2)
    pool = [n for n in g["nodes"].values() if not kind or n["kind"] == kind]
    hit = [n["id"] for n in pool if n["name"] == name] or [n["id"] for n in pool if n["name"].lower() == name.lower()]
    if not hit and "::" in name:
        t, fld = name.split("::", 1)
        for m2 in g.get("toMap", {}).values():
            if t in m2:
                nid = f"field:{m2[t][0]}:{m2[t][1]}::{fld}"
                if nid in g["nodes"]:
                    hit.append(nid)
    if not hit:
        near = [n for n in pool if name.lower() in n["name"].lower()][:15]
        if near:
            die("no exact match. Did you mean:\n" + "\n".join(f"  {n['kind']}:{n['name']}  ({n['file']})" for n in near), 1)
        die(f"nothing named {name!r} in the index. If it is new, run `mochi index`.", 1)
    return sorted(set(hit))


def label(nid: str) -> str:
    kind, file, name = nid.split(":", 2)
    return f"{KIND_LABEL.get(kind, kind):<11} {name}  ({file})"


def cmd_refs(a) -> int:
    g = load_graph()
    out_e = defaultdict(list)
    for x, y, k in g["edges"]:
        out_e[x].append((y, k))
    lines = []
    for nid in resolve(a.name, g):
        uses = sorted(set(out_e.get(nid, [])))
        lines.append(f"{label(nid)} uses {len(uses)}:")
        lines += [f"  → {label(y)}  [{k}]" for y, k in uses] or ["  (nothing it refers to was found)"]
    emit(lines, "refs")
    return 0


def cmd_impact(a) -> int:
    g = load_graph()
    inc = defaultdict(list)
    for x, y, k in g["edges"]:
        inc[y].append((x, k))
    lines = []
    for nid in resolve(a.name, g):
        direct = sorted(set(inc.get(nid, [])))
        lines.append(f"What uses {label(nid)}: {len(direct)} direct")
        seen = {nid} | {x for x, _ in direct}
        lines += [f"  ← {label(x)}  [{k}]" for x, k in direct]
        if a.depth >= 2:
            second = []
            for x, _ in direct:
                for y, k in sorted(set(inc.get(x, []))):
                    if y not in seen:
                        seen.add(y)
                        second.append((x, y, k))
            if second:
                lines.append(f"  and through those, {len(second)} more:")
                lines += [f"    ← {label(y)}  [{k} → {x.split(':', 2)[2]}]" for x, y, k in second]
        if not direct:
            lines.append("  nothing in the index uses it. Names chosen at run time can't be seen: see `mochi check`.")
    emit(lines, "impact")
    return 0


def cmd_check(a) -> int:
    g = load_graph()
    order = {"error": 0, "warning": 1, "info": 2}
    iss = sorted((i for i in g["issues"] if order[i["level"]] <= order[a.level]), key=lambda i: (order[i["level"]], i["where"]))
    c = Counter(i["level"] for i in g["issues"])
    lines = [f"Index built {g['generated']}: {c['error']} errors, {c['warning']} warnings, {c['info']} notes"]
    lines += [f"  {i['level']:<7} {i['where']}: {i['text']}" for i in iss]
    emit(lines, "check")
    return 1 if c["error"] else 0


def cmd_show(a) -> int:
    if a.live:
        refresh_index(a.file, False)
    objs = load_json(KIT / "index" / "objects.json", None)
    if objs is None:
        die("no index yet. Run `mochi index` first.", 1)
    kind, name, section = a.kind, a.name, None
    if kind == "field":
        if "::" not in name:
            die("give the field as Table::Field (a table occurrence name works too)", 1)
        t, section = name.split("::", 1)
        tables = {t} | {m[t][1] for m in load_json(KIT / "index" / "graph.json", {}).get("toMap", {}).values() if t in m}
        kind, cands = "table", [o for o in objs if o["kind"] == "table" and o["name"] in tables]
    else:
        cands = ([o for o in objs if o["kind"] == kind and o["name"] == name]
                 or [o for o in objs if o["kind"] == kind and o["name"].lower() == name.lower()])
    if a.file:
        cands = [o for o in cands if o["file"] == a.file]
    if not cands:
        near = [o for o in objs if o["kind"] == kind and (section or name).lower() in o["name"].lower()][:15]
        hint = ("\nDid you mean:\n" + "\n".join(f"  {o['name']}  ({o['file']})" for o in near)) if near else ""
        die(f"no {a.kind} named {a.name!r} in the index.{hint}", 1)
    lines = []
    for o in cands:
        text = (ROOT / o["path"]).read_text(encoding="utf-8").splitlines()
        if section is not None:
            if f"## {section}" not in text:
                lines.append(f"Table {o['name']} ({o['file']}) has no field {section}.")
                continue
            i = text.index(f"## {section}")
            j = next((k for k in range(i + 1, len(text)) if text[k].startswith("## ")), len(text))
            text = [text[0], text[1]] + text[i:j]
        lines += text
    start, n = max(1, a.start), a.lines or CFG["showLines"]
    print("\n".join(lines[start - 1:start - 1 + n]))
    if start - 1 + n < len(lines):
        print(f"... lines {start + n}-{len(lines)} not shown: add --start {start + n}   (file: {cands[0]['path']})")
    return 0


def cmd_find(a) -> int:
    if a.live:
        key = default_file(a.file)
        res, err = run_ops(key, [{"op": "search:text", "term": a.text}])
        if not res:
            die(f"no answer from FileMaker.\n{tail(err)}\n{SIGN_IN_HINT}")
        if res[0].get("status") != "ok":
            die(f"search failed: {err_msg(res[0])}", 1)
        r = res[0].get("result")
        items = r.get("items") if isinstance(r, dict) and "items" in r else r if isinstance(r, list) else [r]
        lines = [f"Live search in {key} for {a.text!r}: {len(items or [])} results"]
        lines += ["  " + short(json.dumps(i, ensure_ascii=False), 220) for i in items or []]
        emit(lines, "find")
        return 0
    objs = load_json(KIT / "index" / "objects.json", None)
    if objs is None:
        die("no index yet. Run `mochi index` first, or add --live.", 1)
    needle, lines = a.text.lower(), []
    for o in objs:
        if (a.file and o["file"] != a.file) or len(lines) >= a.limit:
            continue
        try:
            text = (ROOT / o["path"]).read_text(encoding="utf-8")
        except OSError:
            continue
        if needle in o["name"].lower() or needle in text.lower():
            for ln in [o["name"]] + text.splitlines()[1:]:
                if needle in ln.lower() and len(lines) < a.limit:
                    lines.append(f"{KIND_LABEL.get(o['kind'], o['kind']):<11} {o['name']} ({o['file']}): {short(ln.strip(), 140)}")
    emit([f"{len(lines)} matches for {a.text!r}" + (" (limit reached; add --limit)" if len(lines) >= a.limit else "")] + lines, "find")
    return 0


# ----------------------------------------------------------------------------- commands: apply and lessons
def op_key(o: dict) -> str:
    return f"{o.get('op')}|{o.get('name') or o.get('id') or o.get('table') or ''}"


def lessons_path() -> Path:
    return KIT / "lessons.json"


def render_lessons(lessons: list) -> None:
    out = ["# Lessons", "",
           "Written by mochi: when an ADK change fails and a corrected version later works, mochi records what fixed it.",
           "Add your own with `mochi lesson \"...\"`. Delete a wrong lesson from lessons.json and run any mochi command.", ""]
    for le in sorted(lessons, key=lambda x: x.get("date", ""), reverse=True):
        times = f" ({le['count']}×)" if le.get("count", 1) > 1 else ""
        out.append(f"- {le.get('date', '')}{times} {le.get('text', '')}")
    (KIT / "lessons.md").write_text("\n".join(out) + "\n", encoding="utf-8")


def add_lesson(p: dict, o: dict) -> str:
    old = p["sample"]
    removed = sorted(set(old) - set(o))
    added = sorted(set(o) - set(old))
    changed = sorted(k for k in set(old) & set(o) if k not in ("op", "name", "id", "table") and old[k] != o[k])
    if removed or added:
        fix = "; ".join(x for x in (f"don't use {', '.join(removed)}" if removed else "",
                                    f"use {', '.join(added)}" if added else "") if x)
    elif changed:
        fix = "it worked after changing " + ", ".join(changed)
    else:
        fix = "the same op worked later, so the cause was the file's state or the order of ops"
    text = f"{o['op']}: \"{short(p['error'], 160)}\" → {fix}"
    lessons = load_json(lessons_path(), [])
    for le in lessons:
        if le.get("op") == o["op"] and le.get("error", "")[:80] == p["error"][:80]:
            le["count"], le["date"] = le.get("count", 1) + 1, now()
            break
    else:
        lessons.append({"op": o["op"], "error": p["error"], "removed": removed, "added": added,
                        "text": text, "date": now(), "count": 1})
    save_json(lessons_path(), lessons)
    render_lessons(lessons)
    return text


def lesson_warnings(ops: list) -> list:
    out = []
    for le in load_json(lessons_path(), []):
        for o in ops:
            if le.get("op") == o.get("op") and any(k in o for k in le.get("removed") or []):
                out.append(f"Lesson: {le['text']}")
                break
    return out


def help_snippet(op: str, n: int = 25) -> list:
    verb, cat = op.split(":", 1)
    try:
        proc = subprocess.run([tool_path("filemaker"), "help", cat, verb], capture_output=True, text=True,
                              encoding="utf-8", errors="replace", timeout=30)
    except (subprocess.SubprocessError, MochiError):
        return []
    text = re.sub(r"\x1b\[[0-9;]*m", "", proc.stdout or proc.stderr)
    return [f"  | {ln}" for ln in text.strip().splitlines()[:n]]


def report_failure(key, ops, res, err, stage) -> list:
    lines = [f"{stage} failed in {key}: nothing was saved."]
    if len(res) != len(ops) and not any(r.get("status") == "error" for r in res):
        return lines + [tail(err), SIGN_IN_HINT]
    pend = load_json(state_dir() / "pending.json", {})
    shown = set()
    for i, (o, r) in enumerate(zip(ops, res), 1):
        if r.get("status") != "error":
            continue
        msg = err_msg(r)
        lines.append(f"  op {i} {o.get('op')} {o.get('name') or o.get('table') or ''}: {short(msg, 300)}")
        pend[op_key(o)] = {"op": o.get("op"), "error": msg, "sample": o, "time": now()}
        if o.get("op") not in shown:
            shown.add(o["op"])
            help_lines = help_snippet(o["op"])
            if help_lines:
                lines.append(f"  ADK help for {o['op']} (first lines; `filemaker help {o['op'].split(':')[1]} {o['op'].split(':')[0]}` for all):")
                lines += help_lines
    save_json(state_dir() / "pending.json", pend)
    lines.append("Fix the ops and run `mochi apply` again. When it works, mochi records the lesson.")
    return lines


def learn(ops: list) -> list:
    pend = load_json(state_dir() / "pending.json", {})
    learned = []
    for o in ops:
        p = pend.pop(op_key(o), None)
        if p is None:
            same = [k for k, v in pend.items() if v.get("op") == o.get("op")]
            p = pend.pop(same[0]) if same else None
        if p:
            learned.append(add_lesson(p, o))
    save_json(state_dir() / "pending.json", pend)
    return learned


def read_back(key: str, ops: list) -> list:
    reads, labels, out = [], [], []
    for o in ops:
        verb, cat = o["op"].split(":", 1)
        what = f"{cat} {o.get('name') or o.get('id') or ''}".strip()
        if verb == "delete":
            out.append(f"  ✓ deleted {what}")
            continue
        if verb in ("read", "search", "evaluate") or cat not in READABLE:
            continue
        r = {"op": f"read:{cat}"}
        if "id" in o:
            r["id"] = o["id"]
        elif "name" in o:
            r["name"] = o.get("newName") or o["name"]
        else:
            continue
        if cat == "field":
            if "table" not in o:
                continue
            r["table"] = o["table"]
        reads.append(r)
        labels.append(what)
    if not reads:
        return out
    res, _ = run_ops(key, reads)
    for i, lab in enumerate(labels):
        r = res[i] if i < len(res) else None
        if r and r.get("status") == "ok":
            d = r.get("result") or {}
            extra = ""
            if isinstance(d, dict) and isinstance(d.get("body"), list):
                extra = f" ({len(d['body'])} steps)"
            elif isinstance(d, dict) and d.get("type") and lab.startswith("field"):
                extra = f" ({d['type']})"
            out.append(f"  ✓ {lab}{extra}")
        else:
            out.append(f"  ? {lab}: could not read it back ({short(err_msg(r) if r else 'no answer', 120)})")
    return out


def cmd_apply(a) -> int:
    key = default_file(a.file)
    path = Path(a.ops)
    if not path.is_file():
        die(f"no such file: {a.ops}", 1)
    ops, bad = [], []
    for n, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        if not line.strip():
            continue
        try:
            o = json.loads(line)
        except json.JSONDecodeError as e:
            bad.append(f"  line {n}: not valid JSON ({e.msg})")
            continue
        if not isinstance(o, dict) or not re.match(r"^[A-Za-z]+:[A-Za-z]+$", str(o.get("op", ""))):
            bad.append(f"  line {n}: each line needs \"op\": \"verb:catalog\", e.g. \"create:script\"")
            continue
        ops.append(o)
    if bad:
        emit(["Not sent to FileMaker (one JSON object per line):"] + bad, "apply")
        return 1
    if not ops:
        die("the ops file is empty", 1)
    lines = lesson_warnings(ops)
    if not a.no_dry_run:
        res, err = run_ops(key, ops, dry_run=True)
        if len(res) != len(ops) or any(r.get("status") == "error" for r in res):
            emit(lines + report_failure(key, ops, res, err, "Dry run"), "apply")
            return 1
    res, err = run_ops(key, ops)
    rolled = '"rolledBack":true' in err.replace(" ", "")
    if len(res) != len(ops) or rolled or any(r.get("status") == "error" for r in res):
        emit(lines + report_failure(key, ops, res, err, "Apply"), "apply")
        return 1
    lines.append(f"Saved {len(ops)} op(s) to {key}.")
    lines += read_back(key, ops)
    lines += [f"Lesson recorded: {t}" for t in learn(ops)]
    if not a.no_index and (KIT / "index" / "graph.json").exists():
        try:
            _, g, reread = refresh_index(key, False)
            errs = sum(1 for i in g["issues"] if i["level"] == "error")
            lines.append(f"Index refreshed ({reread.get(key, 0)} objects re-read; {errs} errors in `mochi check`).")
        except MochiError as e:
            lines.append(f"Saved, but the index was not refreshed ({short(e.args[0], 120)}). Run `mochi index`.")
    emit(lines, "apply")
    return 0


def cmd_lesson(a) -> int:
    lessons = load_json(lessons_path(), [])
    lessons.append({"op": "note", "error": "", "removed": [], "added": [], "text": a.text, "date": now(), "count": 1})
    save_json(lessons_path(), lessons)
    render_lessons(lessons)
    print(f"Lesson added ({len(lessons)} in .mochi/lessons.md).")
    return 0


# ----------------------------------------------------------------------------- commands: tests
def dig(obj, path: str):
    for part in str(path).split("."):
        if isinstance(obj, list) and part.isdigit() and int(part) < len(obj):
            obj = obj[int(part)]
        elif isinstance(obj, dict) and part in obj:
            obj = obj[part]
        else:
            return None
    return obj


def same(got, want) -> bool:
    if got == want:
        return True
    try:
        return float(got) == float(want)
    except (TypeError, ValueError):
        return str(got) == str(want)


def run_case(script: str, key: str | None, case: dict):
    param = case.get("parameter")
    if param is not None and not isinstance(param, str):
        param = json.dumps(param, ensure_ascii=False)
    cmd = [tool_path("adk"), "script", "run", "--json"]
    if key:
        cmd += ["--file", key]
    if param is not None:
        cmd += ["--parameter", param]
    if case.get("timeout"):
        cmd += ["--timeout", str(case["timeout"])]
    cmd.append(script)
    proc = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", cwd=ROOT)
    raw = (proc.stdout or "").strip()
    result = raw
    try:
        d = json.loads(raw)
        if isinstance(d, dict) and "result" in d:
            result = d["result"]
    except json.JSONDecodeError:
        pass
    if proc.returncode != 0:
        return False, short(raw or proc.stderr, 200), "adk could not run the script"
    text = result if isinstance(result, str) else json.dumps(result, ensure_ascii=False)
    parsed = result if isinstance(result, (dict, list)) else None
    if parsed is None:
        try:
            parsed = json.loads(text)
        except (json.JSONDecodeError, TypeError):
            parsed = None
    exp = case.get("expect") or {}
    if "equals" in exp and text != str(exp["equals"]):
        return False, short(text, 200), f"expected exactly {short(exp['equals'], 80)!r}"
    if "contains" in exp and str(exp["contains"]) not in text:
        return False, short(text, 200), f"expected it to contain {exp['contains']!r}"
    for path, want in (exp.get("json") or {}).items():
        got = dig(parsed, path)
        if not same(got, want):
            return False, short(text, 200), f"{path} is {got!r}, expected {want!r}"
    return True, short(text, 120), ""


def run_tests(script: str | None, every: bool) -> tuple:
    tdir = KIT / "tests"
    tdir.mkdir(parents=True, exist_ok=True)
    if every:
        files = sorted(p for p in tdir.glob("*.cases.json") if not p.name.startswith("_"))
    else:
        p = tdir / f"{safe(script)}.cases.json"
        if not p.exists():
            die(f"no test cases for {script!r}. Create them with: mochi test --init \"{script}\"", 1)
        files = [p]
    lines, passed, failed = [], 0, 0
    for p in files:
        spec = load_json(p, None)
        if not isinstance(spec, dict) or not spec.get("script"):
            lines.append(f"✗ {p.name}: not a valid cases file (needs \"script\" and \"cases\")")
            failed += 1
            continue
        key = spec.get("file") or (file_keys()[0] if len(file_keys()) == 1 else None)
        lines.append(f"{spec['script']}" + (f"  ({key})" if key else ""))
        for c in spec.get("cases") or []:
            ok, got, why = run_case(spec["script"], key, c)
            passed, failed = passed + ok, failed + (not ok)
            lines.append(f"  {'PASS' if ok else 'FAIL'}  {c.get('name', '(unnamed case)')}" + ("" if ok else f": {why}; got {got}"))
    return lines, passed, failed, len(files)


def cmd_test(a) -> int:
    if a.init:
        p = KIT / "tests" / f"{safe(a.init)}.cases.json"
        if p.exists():
            die(f"{relpath(p)} already exists", 1)
        save_json(p, {"script": a.init, "file": None, "cases": [
            {"name": "works with good input", "parameter": {"example": 1}, "expect": {"json": {"errorCode": 0}}},
            {"name": "refuses bad input", "parameter": {}, "expect": {"contains": "error"}}]}, indent=2)
        print(f"Created {relpath(p)}. Edit the cases, then run: mochi test \"{a.init}\"")
        return 0
    if not a.all and not a.script:
        die("name a script, or use --all", 1)
    lines, passed, failed, nfiles = run_tests(a.script, a.all)
    if not nfiles:
        print("No test cases yet. Create some with: mochi test --init \"<Script Name>\"")
        return 0
    emit([f"Tests: {passed} passed, {failed} failed"] + lines, "test")
    return 1 if failed else 0


# ----------------------------------------------------------------------------- commands: session
def cmd_start(a) -> int:
    hp = KIT / "handoff.md"
    if a.task:
        text = hp.read_text(encoding="utf-8") if hp.exists() else HANDOFF_TEMPLATE
        stamp = f"Task: {a.task} (started {now()})"
        text = re.sub(r"(?m)^Task:.*$", lambda _: stamp, text, count=1) if re.search(r"(?m)^Task:", text) else stamp + "\n\n" + text
        hp.write_text(text, encoding="utf-8")
    lines = ["== Handoff (.mochi/handoff.md)"]
    lines += hp.read_text(encoding="utf-8").splitlines()[:120] if hp.exists() else ["(none yet)"]
    lessons = sorted(load_json(lessons_path(), []), key=lambda x: x.get("date", ""), reverse=True)
    lines.append(f"== Lessons: {len(lessons)} recorded" + (f", newest {CFG['lessonsShown']} shown" if len(lessons) > CFG["lessonsShown"] else ""))
    lines += [f"- {le['text']}" + (f" ({le['count']}×)" if le.get("count", 1) > 1 else "") for le in lessons[:CFG["lessonsShown"]]]
    g = load_json(KIT / "index" / "graph.json", None)
    if g:
        c = Counter(i["level"] for i in g["issues"])
        lines.append(f"== Index: built {g['generated']}, {len(g['nodes'])} objects, {c['error']} errors, {c['warning']} warnings (`mochi check`)")
    else:
        lines.append("== Index: not built yet. Run `mochi index` (FileMaker Pro must have the files open).")
    ntests = len([p for p in (KIT / "tests").glob("*.cases.json") if not p.name.startswith("_")]) if (KIT / "tests").exists() else 0
    lines.append(f"== Tests: {ntests} scripts have test cases")
    lines.append("== Rules: one task per session · `mochi impact` before renaming or removing anything · "
                 "`mochi apply` for schema changes · `mochi test` before finishing · `mochi close` at the end")
    emit(lines, "start", limit=CFG["showLines"])
    return 0


def cmd_close(a) -> int:
    lines = []
    if not a.no_index and (KIT / "index" / "graph.json").exists():
        try:
            _, g, reread = refresh_index(None, False)
            c = Counter(i["level"] for i in g["issues"])
            lines.append(f"Index refreshed ({sum(reread.values())} objects re-read): {c['error']} errors, {c['warning']} warnings.")
        except MochiError as e:
            lines.append(f"Index not refreshed: {short(e.args[0], 160)}")
    if not a.no_tests:
        tl, passed, failed, nfiles = run_tests(None, True)
        lines += [f"Tests: {passed} passed, {failed} failed"] + [ln for ln in tl if "FAIL" in ln or ln.startswith("✗")] if nfiles else ["Tests: none yet"]
    hp = KIT / "handoff.md"
    if not hp.exists():
        hp.write_text(HANDOFF_TEMPLATE, encoding="utf-8")
    lines += ["Next: update .mochi/handoff.md (what is done, the next step, open questions; keep it under about 60 lines).",
              "Then start a new session and run `mochi start`. A fresh session costs a fraction of a long one per step."]
    emit(lines, "close")
    return 0


def k(n: float) -> str:
    return f"{n / 1e6:.1f}M" if n >= 1e6 else f"{n / 1e3:.0f}k"


def session_stats(path: Path) -> dict:
    seen, tools_seen = set(), set()
    u, tools = Counter(), Counter()
    calls, errors, humans, ctx, first, last = 0, 0, 0, [], None, None
    with open(path, encoding="utf-8", errors="replace") as fh:
        for line in fh:
            try:
                e = json.loads(line)
            except json.JSONDecodeError:
                continue
            ts = e.get("timestamp")
            if ts:
                first = min(first, ts) if first else ts
                last = max(last, ts) if last else ts
            m = e.get("message") or {}
            c = m.get("content")
            if e.get("type") == "assistant":
                us, key = m.get("usage") or {}, (m.get("id"), e.get("requestId"))
                if us and key not in seen:
                    seen.add(key)
                    calls += 1
                    for f in ("input_tokens", "cache_creation_input_tokens", "cache_read_input_tokens", "output_tokens"):
                        u[f] += us.get(f) or 0
                    ctx.append((us.get("input_tokens") or 0) + (us.get("cache_read_input_tokens") or 0) + (us.get("cache_creation_input_tokens") or 0))
                for x in c if isinstance(c, list) else []:
                    if isinstance(x, dict) and x.get("type") == "tool_use" and x.get("id") not in tools_seen:
                        tools_seen.add(x.get("id"))
                        tools[str(x.get("name", "?")).split("__")[-1]] += 1
            elif e.get("type") == "user" and not e.get("isMeta") and not e.get("isCompactSummary"):
                if isinstance(c, str) and not c.startswith("<"):
                    humans += 1
                for x in c if isinstance(c, list) else []:
                    if isinstance(x, dict) and x.get("type") == "tool_result" and x.get("is_error"):
                        errors += 1
                    elif isinstance(x, dict) and x.get("type") == "text" and not str(x.get("text", "")).startswith("<"):
                        humans += 1
    weighted = u["input_tokens"] + 1.25 * u["cache_creation_input_tokens"] + 0.1 * u["cache_read_input_tokens"] + 5 * u["output_tokens"]
    return {"calls": calls, "u": u, "ctx": ctx, "tools": tools, "errors": errors, "humans": humans,
            "first": first, "last": last, "weighted": weighted}


def cmd_usage(a) -> int:
    base = Path(os.environ.get("CLAUDE_CONFIG_DIR") or Path.home() / ".claude") / "projects" / re.sub(r"[^A-Za-z0-9]", "-", str(ROOT))
    if not base.is_dir():
        die(f"no Claude Code sessions found for this folder (looked in {base}). `usage` reads Claude Code's local logs only.", 1)
    sessions = sorted(base.glob("*.jsonl"), key=lambda p: p.stat().st_mtime, reverse=True)[: a.sessions]
    warn = CFG["contextWarnTokens"]
    lines = ["Token use per session (input-equivalent: re-reading counts 0.1×, writing 5×, as API prices weigh them)", ""]
    tips = set()
    for p in sessions:
        s = session_stats(p)
        if not s["calls"]:
            continue
        u, w, ctx = s["u"], s["weighted"], s["ctx"]
        reread = 0.1 * u["cache_read_input_tokens"] / w if w else 0
        writing = 5 * u["output_tokens"] / w if w else 0
        subs = list((p.parent / p.stem / "subagents").glob("*.jsonl"))
        sub_w = sum(session_stats(x)["weighted"] for x in subs)
        lines += [f"Session {p.stem[:8]} · {str(s['first'])[:16]} → {str(s['last'])[:16]} · {s['calls']} model calls · {s['humans']} of your messages",
                  f"  conversation size per call: average {k(sum(ctx) / len(ctx))}, largest {k(max(ctx))}; "
                  f"{sum(1 for x in ctx if x > warn)} calls above {k(warn)}",
                  f"  tokens: {k(w)} · re-reading the conversation {reread:.0%} · writing {writing:.0%}",
                  "  most used tools: " + " · ".join(f"{n} {c}" for n, c in s["tools"].most_common(6)),
                  f"  failed tool calls: {s['errors']}" + (f" · subagents: {len(subs)} ({k(sub_w)})" if subs else ""), ""]
        if sum(ctx) / len(ctx) > warn:
            tips.add("Most of the cost is re-reading a long conversation. Use one session per task: `mochi close`, new session, `mochi start`.")
        if s["errors"] > 0.05 * s["calls"]:
            tips.add("Many tool calls failed. Read the lessons (`mochi start`) and use `mochi apply`, which shows ADK's help on failure.")
        if sub_w > 0.3 * w:
            tips.add("Subagents cost a lot here. Use them for wide searches with a short answer, not for routine steps.")
    lines += [f"Tip: {t}" for t in sorted(tips)]
    emit(lines, "usage", limit=80)
    return 0


# ----------------------------------------------------------------------------- commands: install
CODE_FILES = ["mochi.py", "mochi", "mochi.cmd", "AGENTS.mochi.md", "hooks/context_guard.py", "hooks/statusline.py", "tests/README.md"]
SEED_FILES = ["mochi.json", "tests/_example.cases.json"]
AGENTS_BLOCK = ("<!-- mochi -->\n## mochi\nThis project uses mochi, a helper kit for ADK (folder `.mochi/`). Before any FileMaker work, "
                "read `.mochi/AGENTS.mochi.md` and run `python3 .mochi/mochi.py start`.\n<!-- /mochi -->\n")
CLAUDE_LINE = "@.mochi/AGENTS.mochi.md"


def settings_file(p: Path) -> dict:
    if not p.exists():
        return {}
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except json.JSONDecodeError:
        die(f"{relpath(p)} is not valid JSON; fix it first (mochi won't overwrite it).")


def cmd_install(a) -> int:
    setup(find_root(a.project))
    done = []
    if HERE.resolve() != KIT.resolve():
        for f in CODE_FILES:
            if (HERE / f).exists():
                (KIT / f).parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(HERE / f, KIT / f)
        for f in SEED_FILES:
            if (HERE / f).exists() and not (KIT / f).exists():
                (KIT / f).parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(HERE / f, KIT / f)
        done.append(f"copied mochi {VERSION} into {KIT_NAME}/ (your lessons, tests, handoff and settings are kept)")
    for d in ("tests", "index"):
        (KIT / d).mkdir(parents=True, exist_ok=True)
    if (KIT / "mochi").exists() and os.name != "nt":
        (KIT / "mochi").chmod(0o755)
    if not (KIT / "handoff.md").exists():
        (KIT / "handoff.md").write_text(HANDOFF_TEMPLATE, encoding="utf-8")
    if not (KIT / "lessons.md").exists():
        render_lessons(load_json(lessons_path(), []))
    cl = ROOT / "CLAUDE.md"
    if cl.exists():
        t = cl.read_text(encoding="utf-8")
        if CLAUDE_LINE not in t:
            cl.write_text(t.rstrip("\n") + "\n\n" + CLAUDE_LINE + "\n", encoding="utf-8")
            done.append(f"CLAUDE.md: added {CLAUDE_LINE}")
    else:
        cl.write_text(("@AGENTS.md\n" if (ROOT / "AGENTS.md").exists() else "") + CLAUDE_LINE + "\n", encoding="utf-8")
        done.append("CLAUDE.md: created, pointing at the mochi rules")
    ag = ROOT / "AGENTS.md"
    t = ag.read_text(encoding="utf-8") if ag.exists() else ""
    if "<!-- mochi -->" not in t:
        ag.write_text((t.rstrip("\n") + "\n\n" if t else "") + AGENTS_BLOCK, encoding="utf-8")
        done.append("AGENTS.md: added the mochi section")
    gi = ROOT / ".gitignore"
    g = gi.read_text(encoding="utf-8") if gi.exists() else ""
    missing = [x for x in (f"{KIT_NAME}/index/", f"{KIT_NAME}/.state/") if x not in g]
    if missing:
        gi.write_text((g.rstrip("\n") + "\n" if g else "") + "\n".join(missing) + "\n", encoding="utf-8")
        done.append(".gitignore: the index and scratch state stay out of git")
    py = "python" if os.name == "nt" else "python3"
    if a.hooks:
        p = ROOT / ".claude" / "settings.json"
        s = settings_file(p)
        groups = s.setdefault("hooks", {}).setdefault("UserPromptSubmit", [])
        if any("mochi/hooks/context_guard.py" in h.get("command", "") for grp in groups for h in grp.get("hooks", [])):
            done.append("context guard hook was already in .claude/settings.json")
        else:
            groups.append({"hooks": [{"type": "command", "command": f'{py} "$CLAUDE_PROJECT_DIR/{KIT_NAME}/hooks/context_guard.py"'}]})
            save_json(p, s, indent=2)
            done.append("added the context guard hook to .claude/settings.json (shared with your team)")
    if a.statusline:
        p = ROOT / ".claude" / "settings.local.json"
        s = settings_file(p)
        if s.get("statusLine") and "mochi" not in json.dumps(s["statusLine"]):
            done.append("you already have a status line in .claude/settings.local.json; left it as it is")
        else:
            s["statusLine"] = {"type": "command", "command": f'{py} "{KIT / "hooks" / "statusline.py"}"'}
            save_json(p, s, indent=2)
            done.append("added the context meter to your status line (.claude/settings.local.json, just for you)")
    print(f"mochi {VERSION} is set up in {ROOT.name}:")
    print("\n".join(f"  - {d}" for d in done) or "  - nothing to change")
    print("Next:")
    print("  1. Make sure FileMaker Pro has the solution's files open (or the server is reachable).")
    print(f"  2. {py} {KIT_NAME}/mochi.py index")
    if not (a.hooks and a.statusline):
        print(f"  3. Claude Code users: {py} {KIT_NAME}/mochi.py install --hooks --statusline")
    return 0


def cmd_uninstall(a) -> int:
    done = []
    cl = ROOT / "CLAUDE.md"
    if cl.exists() and CLAUDE_LINE in cl.read_text(encoding="utf-8"):
        cl.write_text(re.sub(r"\n*" + re.escape(CLAUDE_LINE) + r"\n?", "\n", cl.read_text(encoding="utf-8")), encoding="utf-8")
        done.append("CLAUDE.md: removed the mochi line")
    ag = ROOT / "AGENTS.md"
    if ag.exists() and "<!-- mochi -->" in ag.read_text(encoding="utf-8"):
        ag.write_text(re.sub(r"\n*<!-- mochi -->.*?<!-- /mochi -->\n?", "\n", ag.read_text(encoding="utf-8"), flags=re.S), encoding="utf-8")
        done.append("AGENTS.md: removed the mochi section")
    p = ROOT / ".claude" / "settings.json"
    s = settings_file(p)
    groups = (s.get("hooks") or {}).get("UserPromptSubmit")
    if groups:
        kept = [grp for grp in groups if not any("mochi/hooks/context_guard.py" in h.get("command", "") for h in grp.get("hooks", []))]
        if len(kept) != len(groups):
            s["hooks"]["UserPromptSubmit"] = kept
            save_json(p, s, indent=2)
            done.append("removed the context guard hook")
    p = ROOT / ".claude" / "settings.local.json"
    s = settings_file(p)
    if s.get("statusLine") and "mochi" in json.dumps(s["statusLine"]):
        del s["statusLine"]
        save_json(p, s, indent=2)
        done.append("removed the status line")
    print("\n".join(f"- {d}" for d in done) or "Nothing to remove.")
    print(f"The {KIT_NAME}/ folder is kept (lessons, tests, handoff). Delete it yourself if you no longer want them.")
    return 0


# ----------------------------------------------------------------------------- main
COMMANDS = {"start": cmd_start, "close": cmd_close, "index": cmd_index, "show": cmd_show, "find": cmd_find,
            "refs": cmd_refs, "impact": cmd_impact, "check": cmd_check, "apply": cmd_apply, "lesson": cmd_lesson,
            "test": cmd_test, "usage": cmd_usage, "uninstall": cmd_uninstall}


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="mochi", description="Helper kit for Claris ADK projects.")
    sub = p.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("start", help="handoff, lessons and index status")
    s.add_argument("task", nargs="?", help="what this session is for")
    s = sub.add_parser("close", help="refresh the index, run tests, hand off")
    s.add_argument("--no-tests", action="store_true")
    s.add_argument("--no-index", action="store_true")
    s = sub.add_parser("index", help="build or refresh the schema index")
    s.add_argument("--file", help="only this file from adk.json")
    s.add_argument("--full", action="store_true", help="re-read everything, ignoring the cache")
    s = sub.add_parser("show", help="readable view of one object")
    s.add_argument("kind", choices=["script", "layout", "table", "field", "cf", "relation", "valuelist", "to"])
    s.add_argument("name")
    s.add_argument("--file")
    s.add_argument("--live", action="store_true", help="refresh the index from the file first")
    s.add_argument("--start", type=int, default=1, help="first line to print")
    s.add_argument("--lines", type=int, help="how many lines to print")
    s = sub.add_parser("find", help="search the index")
    s.add_argument("text")
    s.add_argument("--live", action="store_true", help="search the live file with ADK instead")
    s.add_argument("--file")
    s.add_argument("--limit", type=int, default=40)
    for name, h in (("refs", "what NAME uses"), ("impact", "what uses NAME")):
        s = sub.add_parser(name, help=h)
        s.add_argument("name", help="a name; prefix with script:, layout:, field:, table:, to:, cf:, valuelist: or relation: if it's ambiguous")
        s.add_argument("--depth", type=int, default=2)
    s = sub.add_parser("check", help="broken references and other issues")
    s.add_argument("--level", choices=["error", "warning", "info"], default="info")
    s = sub.add_parser("apply", help="dry run, apply, read back and re-index")
    s.add_argument("ops", help="NDJSON file: one ADK op per line")
    s.add_argument("--file", help="which file from adk.json")
    s.add_argument("--no-dry-run", action="store_true")
    s.add_argument("--no-index", action="store_true")
    s = sub.add_parser("test", help="run script test cases")
    s.add_argument("script", nargs="?")
    s.add_argument("--all", action="store_true")
    s.add_argument("--init", metavar="SCRIPT", help="create a test cases file for SCRIPT")
    s = sub.add_parser("lesson", help="add a lesson by hand")
    s.add_argument("text")
    s = sub.add_parser("usage", help="where this project's Claude Code tokens went")
    s.add_argument("--sessions", type=int, default=5)
    s = sub.add_parser("install", help="set up mochi in this ADK project")
    s.add_argument("--project", help="the ADK project folder (default: here)")
    s.add_argument("--hooks", action="store_true", help="add the Claude Code context guard")
    s.add_argument("--statusline", action="store_true", help="add the context meter to your Claude Code status line")
    sub.add_parser("uninstall", help="remove mochi's lines from CLAUDE.md, AGENTS.md and Claude Code settings")
    return p


def main(argv=None) -> int:
    global FULL_OUTPUT
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, ValueError):
        pass
    argv = list(sys.argv[1:] if argv is None else argv)
    if "--full-output" in argv:
        argv.remove("--full-output")
        FULL_OUTPUT = True
    try:
        if not argv or argv[0] in ("help", "-h", "--help"):
            print(__doc__)
            return 0
        if argv[0] in ("version", "--version"):
            print(f"mochi {VERSION}")
            return 0
        if argv[0] not in COMMANDS and argv[0] != "install":
            return subprocess.call([tool_path("adk"), *argv])
        a = build_parser().parse_args(argv)
        if a.cmd == "install":
            return cmd_install(a)
        setup(find_root())
        return COMMANDS[a.cmd](a) or 0
    except MochiError as e:
        print(f"mochi: {e.args[0]}", file=sys.stderr)
        return e.args[1] if len(e.args) > 1 else 2
    except KeyboardInterrupt:
        return 130


if __name__ == "__main__":
    sys.exit(main())
