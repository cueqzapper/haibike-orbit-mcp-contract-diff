#!/usr/bin/env python3
"""Snapshot the tools of an MCP server and compare two snapshots for breaking changes.

Standard library only. Two commands:
  snapshot URL -o new.json      initialize + tools/list over Streamable HTTP (never calls a tool)
  diff old.json new.json        exit 0 = nothing breaking found, 1 = breaking (or review with --strict), 2 = error
"""
import argparse
import json
import os
import sys
import urllib.error
import urllib.parse
import urllib.request

__version__ = "0.1.2"
PROTOCOL = "2025-06-18"
MAX_BYTES = 10_000_000
BREAKING, REVIEW, INFO = "breaking", "review", "info"
ORDER = {BREAKING: 0, REVIEW: 1, INFO: 2}
# Constraint -> +1 if a higher value accepts fewer inputs, -1 if a lower value does.
BOUNDS = {"minimum": 1, "exclusiveMinimum": 1, "minLength": 1, "minItems": 1, "minProperties": 1,
          "maximum": -1, "exclusiveMaximum": -1, "maxLength": -1, "maxItems": -1, "maxProperties": -1}
TEXT = {"description", "title", "default", "examples", "$schema", "$comment", "$id"}
STRUCT = {"type", "enum", "const", "properties", "required", "items", "additionalProperties"}


class Error(Exception):
    pass


def canon(x):
    return json.dumps(x, sort_keys=True, ensure_ascii=False)


def types(schema):
    """Set of allowed JSON types, or None when the schema does not restrict them."""
    t = schema.get("type")
    if t is None:
        return None
    out = set(t) if isinstance(t, list) else {t}
    return out | {"integer"} if "number" in out else out


def allowed(schema):
    """Set of allowed literal values (canonical JSON), or None when not restricted."""
    if "const" in schema:
        return {canon(schema["const"])}
    return {canon(v) for v in schema["enum"]} if "enum" in schema else None


def narrowed(old, new):
    """(values no longer accepted, values newly accepted); None means unrestricted."""
    if old == new:
        return False, False
    if old is None:
        return True, False
    if new is None:
        return False, True
    return bool(old - new), bool(new - old)


def show(s):
    return "any" if s is None else "|".join(sorted(s))


def compare_schema(old, new, path, out, side):
    """side 'input': accepting less breaks callers. side 'output': returning more kinds breaks readers."""
    if canon(old) == canon(new):
        return
    if not isinstance(old, dict) or not isinstance(new, dict):
        out.append((REVIEW, path, "schema changed between a boolean and an object form"))
        return

    def judge(less, more):
        if side == "input":
            return BREAKING if less else INFO
        return BREAKING if more else INFO

    for label, fn in (("type", types), ("allowed values", allowed)):
        a, b = fn(old), fn(new)
        less, more = narrowed(a, b)
        if less or more:
            out.append((judge(less, more), path, f"{label} changed: {show(a)} -> {show(b)}"))

    for key, sign in BOUNDS.items():
        a, b = old.get(key), new.get(key)
        if a == b:
            continue
        less = a is None or (b is not None and (b - a) * sign > 0)
        out.append((judge(less, not less), path, f"{key} changed: {a} -> {b}"))

    op, np = old.get("properties") or {}, new.get("properties") or {}
    oreq, nreq = set(old.get("required") or []), set(new.get("required") or [])
    for name in sorted(op.keys() - np.keys()):
        if side == "output":
            out.append((BREAKING, f"{path}.{name}", "field removed from the output"))
        elif new.get("additionalProperties") is False:
            out.append((BREAKING, f"{path}.{name}", "parameter removed and extra parameters are rejected"))
        else:
            out.append((REVIEW, f"{path}.{name}", "parameter removed; callers that send it may be ignored"))
    for name in sorted(np.keys() - op.keys()):
        if side == "input" and name in nreq:
            out.append((BREAKING, f"{path}.{name}", "new required parameter"))
        else:
            extra = old.get("additionalProperties", True)  # what the old schema said about this name
            if extra is False:
                level, note = (BREAKING, "new field; the old schema promised no extra fields") if side == "output" \
                    else (INFO, "new optional parameter")
            elif canon(extra) in ("true", "{}") and (side == "output" or np[name] in (True, {})):
                level, note = INFO, "new field" if side == "output" else "new optional parameter"
            else:
                level, note = REVIEW, "new constraint on a name the old schema left open"
            out.append((level, f"{path}.{name}", note))
    for name in sorted(op.keys() & np.keys()):
        compare_schema(op[name], np[name], f"{path}.{name}", out, side)
    for name in sorted(nreq - oreq):
        if name in op or name not in np:
            out.append((BREAKING if side == "input" else INFO, f"{path}.{name}", "became required"))
    for name in sorted(oreq - nreq):
        # "required" needs no matching entry in "properties"; a field that vanished from them is reported above
        if name in np or name not in op:
            out.append((INFO if side == "input" else BREAKING, f"{path}.{name}", "is no longer required"))

    if "items" in old and "items" in new:
        compare_schema(old["items"], new["items"], path + "[]", out, side)
    elif ("items" in old) != ("items" in new):
        out.append((REVIEW, path, "item schema added or removed"))

    a, b = old.get("additionalProperties", True), new.get("additionalProperties", True)
    if canon(a) != canon(b):
        if b is False and side == "input":
            out.append((BREAKING, path, "extra parameters are now rejected"))
        elif a is False and b is True and side == "input":
            out.append((INFO, path, "extra parameters are now accepted"))
        else:
            out.append((REVIEW, path, "additionalProperties changed"))

    for key in sorted((old.keys() | new.keys()) - STRUCT - BOUNDS.keys()):
        if canon(old.get(key)) != canon(new.get(key)):
            if key == "description":
                out.append((REVIEW, path, "description changed (models read it)"))
            elif key in TEXT:
                out.append((INFO, path, f"{key} changed"))
            else:  # anyOf, $ref, $defs, pattern, format, ...: never guess that it is compatible
                out.append((REVIEW, path, f"{key} changed; not analysed, compare by hand"))


def tools_of(doc):
    """Accept our snapshot, a raw tools/list result, a JSON-RPC answer or a plain list."""
    if isinstance(doc, dict) and isinstance(doc.get("result"), dict):
        doc = doc["result"]
    if isinstance(doc, dict) and doc.get("nextCursor"):
        raise Error("incomplete list: it has a nextCursor; collect all pages first")
    lst = doc.get("tools") if isinstance(doc, dict) else doc
    if not isinstance(lst, list):
        raise Error("no tools list found")
    out = {}
    for t in lst:
        if not isinstance(t, dict) or not isinstance(t.get("name"), str):
            raise Error("a tool without a name")
        if t["name"] in out:
            raise Error(f"duplicate tool name {t['name']!r}")
        out[t["name"]] = t
    return out


def compare(old_doc, new_doc):
    old, new = tools_of(old_doc), tools_of(new_doc)
    out = [(BREAKING, n, "tool removed") for n in old.keys() - new.keys()]
    out += [(REVIEW, n, "tool added (new capability for agents)") for n in new.keys() - old.keys()]
    for n in old.keys() & new.keys():
        a, b = old[n], new[n]
        compare_schema(a.get("inputSchema", {}), b.get("inputSchema", {}), n, out, "input")
        if ("outputSchema" in a) != ("outputSchema" in b):
            gone = "outputSchema" in a
            out.append((BREAKING if gone else INFO, n, "output schema " + ("removed" if gone else "added")))
        elif "outputSchema" in a:
            compare_schema(a["outputSchema"], b["outputSchema"], n + " -> output", out, "output")
        if a.get("description") != b.get("description"):
            out.append((REVIEW, n, "tool description changed (models read it)"))
        x, y = a.get("annotations") or {}, b.get("annotations") or {}
        for k in sorted(x.keys() | y.keys()):
            if x.get(k) != y.get(k):
                out.append((INFO if k == "title" else REVIEW, n, f"annotation {k}: {x.get(k)} -> {y.get(k)}"))
    return sorted(out, key=lambda f: (ORDER[f[0]], f[1], f[2]))


def _answer(raw, ctype, want):
    """Find the JSON-RPC answer with id `want` in a JSON or SSE body."""
    if "text/event-stream" in ctype:
        msgs, data = [], []
        for line in raw.splitlines() + [""]:
            if line.startswith("data:"):
                data.append(line[5:].removeprefix(" "))
            elif not line and data:
                msgs.append(json.loads("\n".join(data)))
                data = []
    else:
        msgs = [json.loads(raw)]
    for m in msgs:
        if isinstance(m, dict) and m.get("id") == want and ("result" in m or "error" in m):
            if "error" in m:
                raise Error(f"server error: {str(m['error'])[:300]}")
            return m["result"]
    raise Error("no answer to the request in the response")


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """A redirect could carry the token to another host: refuse it."""

    def redirect_request(self, *a, **k):
        return None


def snapshot(url, token=None, timeout=30, max_pages=50):
    u = urllib.parse.urlsplit(url)
    if u.username is not None or not (u.scheme == "https" or (u.scheme == "http" and u.hostname in ("localhost", "127.0.0.1"))):
        raise Error("only https:// (or http://localhost, http://127.0.0.1) is allowed")
    opener = urllib.request.build_opener(_NoRedirect)
    head = {"content-type": "application/json", "accept": "application/json, text/event-stream",
            "user-agent": f"mcp-contract-diff/{__version__}"}
    if token:
        head["authorization"] = f"Bearer {token}"

    def post(method, params, rid):
        body = {"jsonrpc": "2.0", "method": method, "params": params}
        if rid is not None:
            body["id"] = rid
        try:
            req = urllib.request.Request(url, json.dumps(body).encode(), head)
            with opener.open(req, timeout=timeout) as r:
                if r.headers.get("mcp-session-id"):
                    head["mcp-session-id"] = r.headers["mcp-session-id"]
                if rid is None:
                    return None
                raw = r.read(MAX_BYTES + 1)
                if len(raw) > MAX_BYTES:
                    raise Error("answer larger than 10 MB")
                return _answer(raw.decode("utf-8"), r.headers.get("content-type", ""), rid)
        except urllib.error.HTTPError as e:
            e.close()
            raise Error(f"HTTP {e.code} on {method}" + (" (token needed?)" if e.code in (401, 403) else "")) from None
        except OSError as e:
            raise Error(f"network error on {method}: {e}") from None

    info = post("initialize", {"protocolVersion": PROTOCOL, "capabilities": {},
                               "clientInfo": {"name": "mcp-contract-diff", "version": __version__}}, 1)
    head["mcp-protocol-version"] = info.get("protocolVersion", PROTOCOL)
    post("notifications/initialized", {}, None)
    tools, cursor = [], None
    for page in range(max_pages):
        res = post("tools/list", {"cursor": cursor} if cursor else {}, page + 2)
        tools += res.get("tools", [])
        cursor = res.get("nextCursor")
        if not cursor:
            break
    else:
        raise Error(f"more than {max_pages} pages; snapshot would be incomplete")
    tools_of(tools)
    return {"protocolVersion": info.get("protocolVersion"), "serverInfo": info.get("serverInfo"),
            "tools": sorted(tools, key=lambda t: t["name"])}


def clean(s):
    """Names come from a foreign server: keep terminal control characters out of the report."""
    return "".join(c if c.isprintable() else "?" for c in s)


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    sub = p.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("snapshot", help="save the tool list of a server")
    s.add_argument("url")
    s.add_argument("-o", "--out", required=True)
    s.add_argument("--token-env", help="name of the environment variable that holds a bearer token")
    d = sub.add_parser("diff", help="compare two saved tool lists")
    d.add_argument("old")
    d.add_argument("new")
    d.add_argument("--json", action="store_true")
    d.add_argument("--strict", action="store_true", help="exit 1 on 'review' findings too")
    a = p.parse_args(argv)
    try:
        if a.cmd == "snapshot":
            token = os.environ.get(a.token_env) if a.token_env else None
            if a.token_env and not token:
                raise Error(f"environment variable {a.token_env} is empty")
            snap = snapshot(a.url, token)
            with open(a.out, "w", encoding="utf-8") as f:
                json.dump(snap, f, indent=2, sort_keys=True, ensure_ascii=False)
                f.write("\n")
            print(f"{len(snap['tools'])} tools saved to {a.out}")
            return 0
        docs = []
        for path in (a.old, a.new):
            with open(path, encoding="utf-8") as f:
                docs.append(json.load(f))
        found = compare(*docs)
    except (Error, OSError, ValueError, TypeError, AttributeError) as e:
        print(f"error: {clean(str(e))}", file=sys.stderr)
        return 2
    if a.json:
        print(json.dumps([dict(zip(("level", "where", "what"), f)) for f in found], indent=2))
    else:
        for level, where, what in found:
            print(f"{level.upper():9}{clean(where)}: {clean(what)}")
        n = {k: sum(f[0] == k for f in found) for k in ORDER}
        print(", ".join(f"{v} {k}" for k, v in n.items()))
    bad = {BREAKING, REVIEW} if a.strict else {BREAKING}
    return int(any(f[0] in bad for f in found))


if __name__ == "__main__":
    sys.exit(main())
