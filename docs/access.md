# Access to the MCP server

New in 0.2. Without keys, the MCP server works as in 0.1: it decides and reads, and never saves.
With keys, every call needs one, and three tools can save to the run history. New in 0.4: five tools that use the
[memory](memory.md), also only with keys.

## Set it up

Make a key for each person and each agent. The key is shown once; the file keeps only its fingerprint.

```
certivyn keys add --file keys.json --actor "screening agent" --allow read save
certivyn keys add --file keys.json --actor "Ann Reviewer" --allow read review
certivyn keys list --file keys.json
certivyn keys revoke --file keys.json --id 1a2b3c4d
```

Then start `certivyn-mcp` with:

| Variable | Meaning |
| --- | --- |
| `CERTIVYN_STORE` | The run history file |
| `CERTIVYN_KEYS_FILE` | The key file. Set it and every call needs a valid key |
| `CERTIVYN_KEY` | stdio only: the key of the one client that started the server |
| `CERTIVYN_MEMORY` | The memory file. Set it and the memory tools appear. The server does not start with it unless there are keys |
| `CERTIVYN_MEMORY_POLICY` | How long facts are kept (a YAML file). Needed to save or read facts |
| `CERTIVYN_MEMORY_GATE` | The gate policy that a run must pass before it may save a fact, by its name in `list_policies` |

Over HTTP the caller sends the key as `Authorization: Bearer <key>`. `CERTIVYN_KEY` is ignored there.

## What a key may do

| Permission | Allows |
| --- | --- |
| any valid key | The gate tools: they only compute |
| `read` | The history tools, and `audit_retrievals`: who used the memory, never the facts |
| `save` | `save_run`, `save_release` |
| `review` | `save_review` |
| `memory-read` | `retrieve_facts`, `get_provenance` |
| `memory-save` | `store_fact` |
| `memory-forget` | `forget` |

Keys made before 0.4 keep working and cannot open the memory. For an agent that remembers, and a person who may remove facts:

```
certivyn keys add --file keys.json --actor "screening agent" --allow read save memory-read memory-save
certivyn keys add --file keys.json --actor "Ann Reviewer" --allow read review memory-read memory-forget
```

- **One key cannot both save and review.** An agent must not approve its own output.
- **One key cannot both save and forget.** An agent must not erase its own tracks.
- **A review is signed by the key's holder.** The caller cannot give another name.
- **The server makes every decision it saves.** A caller sends a run or a report, never a finished decision.
- **A key with `--tenant` sees and saves only that tenant,** in the history and in the memory. Two checks cover the whole file:
  `verify_history` shows how many entries there are in total, and if the memory file was changed, `audit_retrievals` names the first
  damaged entry or fact ID, even another tenant's. Neither shows what is in them.
- **A revoked key stops at once,** even in an open session.

## If something is wrong, nobody gets in

A missing or damaged key file stops the server from starting; if it breaks later, every call is refused. A
history is never served over HTTP without keys, and a memory is never served without keys at all: the server refuses to start.

## What this does not do

- **It does not encrypt the connection.** Over a network, put the server behind HTTPS, or keys can be read on the way.
- **It does not protect the files.** Anyone who can open the history or key file directly bypasses the server.
- **It does not limit how often a key is used,** or make keys expire. Revoke the ones you no longer need.
- **A key proves who was given it, not who is using it.** Never give an agent a person's review key.

## Your own sign-on

The check is a plug-in point. Anything with an `authenticate(token)` method that returns a `Principal`, or `None`
to refuse, can replace the key file:

```python
from certivyn.access import Principal
from certivyn.mcp_server.server import build_server

class CompanySignOn:
    def authenticate(self, token):
        user = check_with_your_provider(token)   # your code
        return Principal(key_id="sso", actor=user.name, permissions=["read"]) if user else None

build_server(CompanySignOn()).run(transport="http")
```
