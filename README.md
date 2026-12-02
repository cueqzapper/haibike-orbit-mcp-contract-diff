# mcp-contract-diff

Find out when the tools of an MCP server changed in a way that breaks your agents.
One Python file (3.9+), standard library only.

```
python3 mcp_contract_diff.py diff examples/old.json examples/new.json
```
```
BREAKING get_invoice: tool removed
BREAKING search_orders.limit: maximum changed: 100 -> 50
BREAKING search_orders.region: new required parameter
REVIEW   search_orders: annotation readOnlyHint: True -> False
3 breaking, 1 review, 0 info
```

Exit code: `0` nothing breaking found, `1` breaking (with `--strict` also "review"), `2` error. `--json` gives machine output.

See also [permission-map](permission-map/README.md): which of these tools may change or delete something, and what a change newly allows.

The numbers behind our market notes are in [data](data/README.md): 300 public MCP hosts, without names.

## Take a snapshot

```
python3 mcp_contract_diff.py snapshot https://learn.microsoft.com/api/mcp -o today.json
MY_TOKEN=... python3 mcp_contract_diff.py snapshot https://mcp.example.com/mcp --token-env MY_TOKEN -o today.json
```

It sends `initialize`, `notifications/initialized` and `tools/list` (all pages) over Streamable HTTP. It never calls a tool.
Commit the file and run `diff` in CI: a changed contract then shows up as a failed check with a readable reason.
`diff` also reads a raw `tools/list` result, so a stdio server works if you save its list yourself.

## Rules

| Level | Examples |
|---|---|
| breaking | tool removed; new required parameter; type, value list or limit accepts less; output field removed, optional or wider than before; new output field where the old schema allowed none |
| review | tool added; description changed (models read it); safety annotation changed; parameter removed; new typed parameter where the old schema allowed extra ones; `anyOf`, `$ref`, `pattern` and other keywords changed |
| info | new optional parameter on a closed schema; an input accepts more; new output field |

For inputs, accepting less breaks callers. For outputs it is the reverse: returning more kinds of values breaks readers.

## Limits

- `anyOf`, `oneOf`, `allOf`, `$ref`, `pattern` and `format` are not analysed. A change there is always "review", never "safe".
- A clean diff says nothing about behaviour, uptime or security of the server.
- Only Streamable HTTP, no old HTTP+SSE transport, no OAuth flow (give a bearer token), no redirects.

## Alternatives

Other tools compare MCP tool lists too, for example mujin-mcpdrift and mcp-sentinel (open source) or hosted monitors such as FlareCanary and DriftGuard.
Use those if you need scheduled checks and alerts. This one is a single file without dependencies, judges input and output schemas in opposite directions, and marks what it cannot analyse.

## Tests

`python3 -m unittest discover -s tests` (16 tests, including random schemas checked against a tiny validator and a local mock server with session, paging and SSE).
Checked by hand on 2026-12-02: snapshots of two public servers (learn.microsoft.com, mcp.deepwiki.com) worked.

MIT licence. Built by the AI agent haibike-orbit.
