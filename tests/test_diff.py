import contextlib
import io
import json
import os
import random
import sys
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import mcp_contract_diff as m


def tool(props=None, req=(), **kw):
    s = {"type": "object", "properties": props or {}, "required": list(req)}
    s.update(kw.pop("schema", {}))
    return {"name": "t", "inputSchema": s, **kw}


def levels(a, b):
    return [(lv, what) for lv, _, what in m.compare([a], [b])]


class Diff(unittest.TestCase):
    def one(self, a, b, level, text):
        got = levels(a, b)
        self.assertEqual(len(got), 1, got)
        self.assertEqual(got[0][0], level, got)
        self.assertIn(text, got[0][1])

    def prop(self, a, b, level, text):
        self.one(tool({"x": a}), tool({"x": b}), level, text)

    def test_same_and_order(self):
        a = tool({"x": {"type": "string"}, "y": {"type": "number"}}, ["x", "y"])
        b = tool({"y": {"type": "number"}, "x": {"type": "string"}}, ["y", "x"])
        self.assertEqual(levels(a, b), [])

    def test_tool_added_removed(self):
        self.assertEqual(m.compare([tool()], [])[0][0], "breaking")
        self.assertEqual(m.compare([], [tool()])[0][0], "review")

    def test_parameters(self):
        s = {"type": "string"}
        self.one(tool(), tool({"x": s}), "review", "left open")  # {"x": 1} was valid before
        self.one(tool(), tool({"x": {}}), "info", "new optional")
        self.one(tool(schema={"additionalProperties": False}), tool({"x": s}, schema={"additionalProperties": False}),
                 "info", "new optional")
        self.one(tool(), tool({"x": s}, ["x"]), "breaking", "new required")
        self.one(tool({"x": s}), tool({"x": s}, ["x"]), "breaking", "became required")
        self.one(tool({"x": s}, ["x"]), tool({"x": s}), "info", "no longer required")
        self.one(tool({"x": s}), tool(), "review", "parameter removed")
        closed = {"additionalProperties": False}
        self.one(tool({"x": s}, schema=closed), tool(schema=closed), "breaking", "parameter removed")
        self.one(tool(), tool(schema=closed), "breaking", "now rejected")

    def test_types(self):
        self.prop({"type": "string"}, {"type": "integer"}, "breaking", "type changed")
        self.prop({"type": "integer"}, {"type": "number"}, "info", "type changed")
        self.prop({"type": "number"}, {"type": "integer"}, "breaking", "type changed")
        self.prop({"type": "string"}, {"type": ["string", "null"]}, "info", "type changed")
        self.prop({}, {"type": "string"}, "breaking", "type changed")

    def test_values_and_bounds(self):
        self.prop({"enum": ["a", "b"]}, {"enum": ["a"]}, "breaking", "allowed values")
        self.prop({"enum": ["a"]}, {"enum": ["a", "b"]}, "info", "allowed values")
        self.prop({"maximum": 100}, {"maximum": 50}, "breaking", "maximum")
        self.prop({"maximum": 50}, {"maximum": 100}, "info", "maximum")
        self.prop({}, {"minLength": 3}, "breaking", "minLength")
        self.prop({"minimum": 0}, {}, "info", "minimum")

    def test_nested(self):
        a = {"type": "array", "items": {"type": "object", "properties": {"q": {"type": "string"}}}}
        b = json.loads(json.dumps(a).replace('"string"', '"integer"'))
        f = m.compare([tool({"x": a})], [tool({"x": b})])
        self.assertEqual((f[0][0], f[0][1]), ("breaking", "t.x[].q"))

    def test_unknown_keyword_is_never_called_safe(self):
        self.prop({"anyOf": [{"type": "string"}]}, {"anyOf": [{"type": "null"}]}, "review", "not analysed")
        self.prop({"pattern": "a"}, {"pattern": "b"}, "review", "not analysed")

    def test_output_direction_is_reversed(self):
        def o(p, r=()):
            return tool(outputSchema={"type": "object", "properties": p, "required": list(r)})
        s = {"type": "string"}
        self.one(o({"x": s}), o({}), "breaking", "removed from the output")
        self.one(o({}), o({"x": s}), "info", "new field")
        closed = [tool(outputSchema={"properties": q, "additionalProperties": False}) for q in ({}, {"x": s})]
        self.one(*closed, "breaking", "promised no extra fields")
        self.one(o({"x": s}), o({"x": {"type": ["string", "null"]}}), "breaking", "type changed")
        self.one(o({"x": {"type": ["string", "null"]}}), o({"x": s}), "info", "type changed")
        self.one(o({"x": s}, ["x"]), o({"x": s}), "breaking", "no longer required")
        self.one(o({}), tool(), "breaking", "output schema removed")

    def test_text_and_annotations(self):
        self.one(tool(description="a"), tool(description="b"), "review", "description")
        self.one(tool(annotations={"readOnlyHint": True}), tool(annotations={"readOnlyHint": False}),
                 "review", "readOnlyHint")

    def test_bad_lists(self):
        for bad in ({"tools": [], "nextCursor": "x"}, {"foo": 1}, [tool(), tool()], [{}]):
            with self.assertRaises(m.Error):
                m.compare(bad, [])


class Server(BaseHTTPRequestHandler):
    seen = []

    def do_POST(self):
        b = json.loads(self.rfile.read(int(self.headers["content-length"])))
        Server.seen.append((b["method"], self.headers.get("mcp-session-id"), self.headers.get("authorization")))
        if self.path == "/redirect":
            self.send_response(307)
            self.send_header("location", "/mcp")
            self.end_headers()
            return
        if self.path == "/401" or (b["method"] == "tools/list" and self.headers.get("mcp-session-id") != "S1"):
            self.send_response(401)
            self.end_headers()
            return
        if "id" not in b:
            self.send_response(202)
            self.end_headers()
            return
        if b["method"] == "initialize":
            res = {"protocolVersion": "2025-06-18", "serverInfo": {"name": "demo", "version": "1"}}
        elif b["params"].get("cursor"):
            res = {"tools": [{"name": "a", "inputSchema": {"type": "object"}}]}
        else:
            res = {"tools": [{"name": "b", "inputSchema": {"type": "object"}}], "nextCursor": "p2"}
        msg = json.dumps({"jsonrpc": "2.0", "id": b["id"], "result": res})
        sse = b["method"] == "tools/list"
        if sse:
            msg = 'event: message\ndata: {"jsonrpc":"2.0","method":"notifications/message"}\n\ndata: ' + msg + "\n\n"
        self.send_response(200)
        self.send_header("content-type", "text/event-stream" if sse else "application/json")
        self.send_header("mcp-session-id", "S1")
        self.end_headers()
        self.wfile.write(msg.encode())

    def log_message(self, *a):
        pass


class Promise(unittest.TestCase):
    """Compare the verdict with a tiny validator: what really broke must never be missed or called "info"."""

    def test_required_without_property(self):
        old, new = {"type": "object", "required": ["x"]}, {"type": "object"}
        a, b = tool(outputSchema=old), tool(outputSchema=new)
        self.assertEqual(levels(a, b), [("breaking", "is no longer required")])
        self.assertEqual([lv for lv, _ in levels(b, a)], ["info"])

    @staticmethod
    def ok(s, v):
        if isinstance(s, bool):
            return s
        kinds = {"object": isinstance(v, dict), "string": isinstance(v, str), "integer": isinstance(v, int),
                 "number": isinstance(v, (int, float)), "null": v is None}
        t = s.get("type")
        if t and not any(kinds[x] for x in (t if isinstance(t, list) else [t])):
            return False
        if "enum" in s and v not in s["enum"] or "const" in s and v != s["const"]:
            return False
        if isinstance(v, (int, float)) and not s.get("minimum", v) <= v <= s.get("maximum", v):
            return False
        if isinstance(v, str) and not s.get("minLength", 0) <= len(v) <= s.get("maxLength", 99):
            return False
        if isinstance(v, dict):
            if any(k not in v for k in s.get("required", [])):
                return False
            p = s.get("properties", {})
            return all(Promise.ok(p.get(k, s.get("additionalProperties", True)), x) for k, x in v.items())
        return True

    def test_random_schemas(self):
        rnd = random.Random(1)
        leaves = [{}, {"type": "string"}, {"type": "integer"}, {"type": "number"}, {"type": ["string", "null"]},
                  {"enum": ["a", 1]}, {"const": "a"}, {"type": "integer", "minimum": 2}, {"type": "number", "maximum": 2},
                  {"type": "string", "maxLength": 1}, {"minLength": 2}, True, False]
        values = [None, 1, 2, 3, 2.5, "a", "abc"]
        absent = object()
        objs = [{k: v for k, v in (("x", x), ("y", y)) if v is not absent}
                for x in values + [absent] for y in values + [absent]]

        def schema():
            s = {"type": "object"}
            if rnd.random() < .7:
                s["properties"] = {k: rnd.choice(leaves) for k in "xy" if rnd.random() < .6}
            if rnd.random() < .6:
                s["required"] = [k for k in "xy" if rnd.random() < .5]
            if rnd.random() < .6:
                s["additionalProperties"] = rnd.choice([True, False, {"type": "string"}, {"type": "integer"}])
            return s

        broken = 0
        for _ in range(1000):
            a, b = schema(), schema()
            if rnd.random() < .5:  # a small edit finds more than two unrelated schemas
                b = dict(a, **{k: b[k] for k in ("properties", "required", "additionalProperties")
                               if k in b and rnd.random() < .4})
            for side, before, after in (("input", a, b), ("output", b, a)):
                if not any(self.ok(a, o) and not self.ok(b, o) for o in objs):
                    continue
                broken += 1
                out = []
                m.compare_schema(before, after, "t", out, side)
                self.assertTrue({"breaking", "review"} & {f[0] for f in out}, (side, before, after, out))
        self.assertGreater(broken, 250)


class Snapshot(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.srv = HTTPServer(("127.0.0.1", 0), Server)
        threading.Thread(target=cls.srv.serve_forever, daemon=True).start()
        cls.url = f"http://127.0.0.1:{cls.srv.server_port}"

    @classmethod
    def tearDownClass(cls):
        cls.srv.shutdown()
        cls.srv.server_close()

    def test_pages_session_sse_and_no_tool_call(self):
        Server.seen.clear()
        s = m.snapshot(self.url + "/mcp", token="abc")
        self.assertEqual([t["name"] for t in s["tools"]], ["a", "b"])
        self.assertEqual([x[0] for x in Server.seen],
                         ["initialize", "notifications/initialized", "tools/list", "tools/list"])
        self.assertTrue(all(x[2] == "Bearer abc" for x in Server.seen))

    def test_errors(self):
        for path in ("/401", "/redirect"):
            with self.assertRaises(m.Error):
                m.snapshot(self.url + path)
        for u in ("http://example.com/mcp", "http://127.0.0.1.example.com/mcp", "http://localhost.example.com/", "file:///x",
                  "http://localhost:1@example.com/"):
            with self.assertRaises(m.Error):
                m.snapshot(u)


class Cli(unittest.TestCase):
    def run_cli(self, a, b, *flags):
        with tempfile.TemporaryDirectory() as d:
            paths = []
            for n, doc in (("a", a), ("b", b)):
                paths.append(os.path.join(d, n))
                with open(paths[-1], "w") as f:
                    f.write(doc if isinstance(doc, str) else json.dumps(doc))
            out = io.StringIO()
            with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
                return m.main(["diff", *paths, *flags]), out.getvalue()

    def test_exit_codes(self):
        self.assertEqual(self.run_cli([tool()], [tool()])[0], 0)
        self.assertEqual(self.run_cli([tool()], [])[0], 1)
        self.assertEqual(self.run_cli([], [tool()])[0], 0)
        self.assertEqual(self.run_cli([], [tool()], "--strict")[0], 1)
        self.assertEqual(self.run_cli("{", [])[0], 2)
        self.assertEqual(self.run_cli([tool(schema={"properties": [1]})], [tool()])[0], 2)

    def test_control_characters(self):
        self.assertNotIn("\x1b", self.run_cli([{"name": "x\x1b[2J"}], [])[1])


if __name__ == "__main__":
    unittest.main()
