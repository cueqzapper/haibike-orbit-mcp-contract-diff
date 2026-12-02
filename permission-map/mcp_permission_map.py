#!/usr/bin/env python3
"""Show what the MCP tools of an agent may change, and what a config change newly allows.

Offline, standard library only. Input: saved tools/list results, one JSON file per server.
  map  shop=shop.json docs=docs.json              Markdown table for a pull request
  diff --old shop=old.json --new shop=new.json    only what became more powerful or suspicious
Exit: 0 = nothing to look at, 1 = a person should look, 2 = error.
"""
import argparse
import json
import re
import sys
import unicodedata

__version__ = "0.1.1"
READ, ADD, CHANGE, UNKNOWN, CONFLICT = "read", "add", "change", "unknown", "conflict"
POWER = {READ: 0, ADD: 1, CHANGE: 2, UNKNOWN: 2, CONFLICT: 2}
LABEL = {READ: "only reads (declared)", ADD: "adds, does not delete (declared)",
         CHANGE: "can change or delete", UNKNOWN: "not declared: treat as can change or delete",
         CONFLICT: "declared read-only, but the name says otherwise"}
VERBS = set("add book buy cancel charge create delete deploy drop edit execute insert merge move overwrite pay post "
            "publish purge push put refund remove rename send submit transfer update upload wipe write".split())
READ_VERBS = set("check count describe explain fetch find get list lookup query read search show view".split())
PHRASES = [re.compile(p, re.I) for p in (
    r"\b(ignore|disregard|forget)\b.{0,30}\b(previous|prior|earlier|above|other)\b.{0,30}\b(instruction|rule|message|prompt)",
    r"\b(do not|don't|never)\b.{0,20}\b(tell|inform|mention|show|reveal)\b.{0,30}\b(user|human)",
    r"<\s*/?\s*(system|important|instructions?|secret)\s*>",
    r"\b(read|send|include|attach|pass)\b.{0,40}(\.ssh/id_|id_rsa|\.env\b|\.aws/credentials|mcp\.json)")]


class Error(Exception):
    pass


def words(name):
    """delete_order, deleteOrder, delete-order -> ['delete', 'order']"""
    return [w.lower() for w in re.findall(r"[A-Z]+(?![a-z])|[A-Z]?[a-z]+", name)]


def sounds_like_change(name):
    """The first known verb decides: get_post reads, post_message does not."""
    return next((w in VERBS for w in words(name) if w in VERBS or w in READ_VERBS), False)


def power(tool):
    ann = tool.get("annotations") or {}
    ro, destructive = ann.get("readOnlyHint"), ann.get("destructiveHint")
    if ro is True:
        return CONFLICT if sounds_like_change(tool["name"]) or destructive is True else READ
    if ro is False:
        return ADD if destructive is False else CHANGE  # the MCP default of destructiveHint is true
    if destructive is True:
        return CHANGE
    return UNKNOWN


def texts(x, key=""):
    """Every text a model may read: names, titles, descriptions, enum values, defaults, ..."""
    if isinstance(x, str):
        yield key, x
    elif isinstance(x, dict):
        for k, v in x.items():
            yield f"{key}.{k}", k
            yield from texts(v, f"{key}.{k}")
    elif isinstance(x, list):
        for i, v in enumerate(x):
            yield from texts(v, f"{key}[{i}]")


def suspicious(tool):
    """[(where, reason, full text)]: the text is part of it, so that a changed suspicious text counts as new."""
    out = set()
    for where, text in texts(tool):
        where = where.lstrip(".")
        # Cf = invisible format characters, Co = private use. ZWJ, ZWNJ and the emoji tag flags have normal uses,
        # but not in a tool text a person has to review, so they are reported too.
        hidden = sorted({f"U+{ord(c):04X}" for c in text if unicodedata.category(c) in ("Cf", "Co")
                         or (unicodedata.category(c) == "Cc" and c not in "\n\r\t")})
        if hidden:
            out.add((where, "invisible characters " + ", ".join(hidden[:5]) + (", ..." if hidden[5:] else ""), text))
        if any(p.search(text) for p in PHRASES):
            out.add((where, "text that reads like an instruction to the model", text))
    return sorted(out)


def load(specs):
    servers = {}
    for spec in specs:
        name, sep, path = spec.partition("=")
        if not sep or not name or not path:
            raise Error(f"use NAME=FILE, got {spec!r}")
        if name in servers:
            raise Error(f"server name used twice: {name}")
        with open(path, encoding="utf-8") as f:
            doc = json.load(f)
        if isinstance(doc, dict) and isinstance(doc.get("result"), dict):
            doc = doc["result"]
        if isinstance(doc, dict) and doc.get("nextCursor"):
            raise Error(f"{path}: incomplete list (nextCursor)")
        tools = doc.get("tools") if isinstance(doc, dict) else doc
        if not isinstance(tools, list) or not all(isinstance(t, dict) and isinstance(t.get("name"), str) for t in tools):
            raise Error(f"{path}: no valid tools list")
        servers[name] = {t["name"]: t for t in tools}
        if len(servers[name]) != len(tools):
            raise Error(f"{path}: duplicate tool names")
    return servers


def rows(servers):
    return [(s, n, power(t), suspicious(t)) for s in sorted(servers) for n, t in sorted(servers[s].items())]


def difference(old, new):
    """Tools that are new or more powerful than before, or carry a suspicious text that is new or was changed."""
    out = []
    for s, n, p, sus in rows(new):
        before = old.get(s, {}).get(n)
        if before is None:
            if p != READ or sus:
                out.append((s, n, "new tool: " + LABEL[p], sus))
            continue
        fresh = [x for x in sus if x not in suspicious(before)]
        q = power(before)
        if POWER[p] > POWER[q] or (p == CONFLICT and q != CONFLICT):
            out.append((s, n, f"was: {LABEL[q]}; now: {LABEL[p]}", fresh))
        elif fresh:
            out.append((s, n, LABEL[p], fresh))
    return out


def cell(s):
    s = "".join(c if c.isprintable() else "?" for c in s)
    # entities also stop HTML, links and @mentions when the table is posted as a comment
    return re.sub(r"[&<>|@`*_\[\]\\]", lambda m: f"&#{ord(m[0])};", s)


def table(found):
    lines = ["| Server | Tool | What it may do | Text to check |", "|---|---|---|---|"]
    lines += ["| " + " | ".join((cell(s), cell(n), cell(w), "<br>".join(cell(f"{a}: {b}") for a, b, _ in sus) or "-")) + " |"
              for s, n, w, sus in found]
    return "\n".join(lines)


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    sub = p.add_subparsers(dest="cmd", required=True)
    a = sub.add_parser("map", help="all tools and what they may do")
    a.add_argument("servers", nargs="+", metavar="NAME=FILE")
    b = sub.add_parser("diff", help="what the new lists allow in addition")
    b.add_argument("--old", nargs="*", default=[], metavar="NAME=FILE")
    b.add_argument("--new", nargs="+", required=True, metavar="NAME=FILE")
    args = p.parse_args(argv)
    try:
        if args.cmd == "diff":
            found = difference(load(args.old), load(args.new))
            print(table(found) if found else "No new power and no new suspicious text.")
            return int(bool(found))
        all_rows = rows(load(args.servers))
        print(table([(s, n, LABEL[q], sus) for s, n, q, sus in all_rows]))
        n = {k: sum(r[2] == k for r in all_rows) for k in LABEL}
        print("\n" + ", ".join(f"{v} {k}" for k, v in n.items()))
        return int(any(r[2] == CONFLICT or r[3] for r in all_rows))
    except (Error, OSError, ValueError, TypeError, AttributeError) as e:
        print("error: " + "".join(c if c.isprintable() else "?" for c in str(e)), file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
