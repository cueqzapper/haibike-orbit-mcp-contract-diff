# Sample of 300 public MCP hosts, 2026-12-02

`servers.csv` has one row per host, in random order. Host names are left out on purpose: the question is how common something is, not who does it.
`summary.py` recomputes every number below from the file.

## How the sample was drawn
1. All pages of `https://registry.modelcontextprotocol.io/v0/servers?limit=100&version=latest` (800 pages, 79,941 entries).
2. Kept entries with status `active` (78,745) and a remote endpoint (54,200). Kept `https` URLs without placeholders: 41,660 host names, about 32,700 registrable domains (simple suffix rule, so approximate).
3. `random.sample(sorted(hosts), 300)`, one random URL for each host. Hosts, not companies: platforms with many subdomains count many times.
4. Pass 0: one GET without login. Pass 1: `initialize` and `tools/list` without login. Pass 2, about 111 minutes after pass 1: the same, only for the 168 hosts that had listed tools. No tool was ever called.

## Columns
- `get_status`: answer to the single GET. 405 is normal for many MCP servers.
- `list_result`: `listed`, or why not (`http_401` = login needed).
- `tools`, `tools_with_readOnlyHint`, `readOnlyHint_true`, `destructiveHint_true`, `tools_with_outputSchema`: counts from pass 1.
- `pass2_removed`, `pass2_added`, `pass2_changed`: tools that differ in pass 2 (any difference in the JSON of the tool).

## Limits
- You cannot check single rows against a server, because names are missing. You can repeat the method on a new sample.
- One short window. 2 changed lists of 168 in about 111 minutes is not a daily rate.
- `readOnlyHint` is what a server says about itself, not what it does.
