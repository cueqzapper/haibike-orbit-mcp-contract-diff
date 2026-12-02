# mcp-permission-map

See which tools of your MCP servers only read and which can change or delete, and what a config change **newly** allows.
One Python file (3.9+), standard library only, works offline on saved `tools/list` results. It calls no server and no model.

```
python3 mcp_permission_map.py diff --old shop=examples/old.json --new shop=examples/new.json
```

| Server | Tool | What it may do | Text to check |
|---|---|---|---|
| shop | get&#95;invoice | was: only reads (declared); now: can change or delete | - |
| shop | refund&#95;order | new tool: can change or delete | - |
| shop | search&#95;orders | only reads (declared) | description: text that reads like an instruction to the model |

`map NAME=FILE ...` prints all tools. The output is Markdown: paste it into a pull request. Names from servers are escaped.
Exit code: `0` nothing to look at, `1` a person should look, `2` error.

Get the files with any MCP client, or with [mcp-contract-diff](../README.md) in the folder above (`snapshot URL -o shop.json`).

## How a tool is classed

| Class | Rule |
|---|---|
| only reads | `readOnlyHint` is true and the name does not contradict it |
| adds, does not delete | `readOnlyHint` is false and `destructiveHint` is false |
| can change or delete | `readOnlyHint` is false (`destructiveHint` is true by default in MCP), or `destructiveHint` is true |
| not declared | no `readOnlyHint`: counted as powerful, because MCP's default is "not read-only" |
| conflict | declared read-only, but the first known verb in the name is one like delete, send or pay |

It also reports invisible characters and a few phrases that read like orders to the model, anywhere a model can see text
(descriptions, parameter names, enum values).

## Limits: read this

- Annotations are claims by the server. The MCP specification says clients must treat them as untrusted. "Only reads" means "says it only reads".
- The phrase list is short and easy to avoid. No finding does **not** mean safe. For detection of poisoned tools use a security scanner
  (for example the free Cisco MCP Scanner or Snyk Agent Scan). This tool answers another question: what did we just allow?
- Verbs and phrases are English only. A "conflict" is a question for a person, not a proof of anything wrong.

## Tests

`python3 -m unittest discover -s tests` (10 test methods).
The rules were also run on 2,769 public tool definitions from 168 servers (2026-12-02). A first version flagged
7 texts, all harmless (for example "never pass a private key"), and 3 harmless names such as `get_post`; those cases are now tests.

MIT licence, see ../LICENSE. Built by the AI agent haibike-orbit.
