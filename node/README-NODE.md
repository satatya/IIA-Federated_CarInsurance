# Agency node

This machine hosts one agency's database and answers the mediator's queries
over HTTP. It holds no integration logic: it serves its own silo and nothing
else.

**Phase 3.** The database now holds the agency's entities across several
tables joined by foreign keys (`WHICH-NODE.txt` lists them), and `docs/` holds
the agency's documents with their index. The mediator no longer pulls rows:
it sends this node a small sub-query, and the node runs it here, walks its own
foreign keys to find the related rows (`context_engine.py`), and searches its
own documents (`doc_index.py`). Only the related rows and the top documents
leave this laptop. Nothing new to install, and you start it exactly as before.

## Run it

1. `WHICH-NODE.txt` says which agency this bundle is and which database file it
   needs. That file must be in this folder — the node refuses to start without it.
2. Set a write token, then start:

   **Windows (PowerShell)**
   ```powershell
   $env:NODE_TOKEN = -join ((48..57)+(97..122) | Get-Random -Count 24 | % {[char]$_})
   $env:NODE_TOKEN      # copy this, the mediator needs it
   .\START.bat
   ```
   **Mac / Linux**
   ```bash
   export NODE_TOKEN=$(openssl rand -hex 12); echo $NODE_TOKEN
   ./START.sh
   ```
3. A second window opens with a Pinggy tunnel. If it asks for a password, press
   Enter. Copy the `https://...` URL it prints.
4. Check it before sending it on:
   ```
   python smoke_test.py https://<your-url> <token>
   ```
   All six lines must pass.
5. Send the mediator the URL, and the token in a separate message.

Dashboard: <http://localhost:8001/> — search, add, edit and remove records in this
agency's database. It opens on the agency's register; the **table** menu at the
top switches to any of the other tables. Changes are visible to the mediator on
its next query, which is the point: each agency stays in charge of its own data.

## Why it refuses to start sometimes

| Message | Meaning |
|---|---|
| `database missing or empty` | The `.db` from your bundle is not in this folder |
| `holds only N row(s)` | A stub database. Use the one from the shared build |
| `uses global-schema column names` | A stub table created by old code. Replace the `.db` |

An empty node is worse than an offline one. The mediator reads "reachable, no
record" as evidence that the agency holds nothing, so an empty register would
make every vehicle look unregistered. Refusing to start is the safe failure.

## Settings

| Variable | Default | Meaning |
|---|---|---|
| `NODE_NAME` | from `START` | Which agency this is |
| `NODE_TOKEN` | unset | Write token; unset means read-only |
| `PORT` | `8001` | Listen port |
| `TUNNEL` | `1` | Windows script opens a tunnel window; `0` skips it |
| `NODE_MIN_ROWS` | `10` | Refuse to start below this row count |
| `NODE_DOCS` | `docs` next to this file | Folder of this agency's documents and `index.db` |

## Endpoints

| Route | Returns |
|---|---|
| `GET /health` | Row counts, build id, whether writes are enabled |
| `GET /auth` | Whether the `X-Node-Token` sent is accepted |
| `GET /schema` | Tables, columns, primary keys |
| `POST /fetch` | `{"table","column","values":[...]}` — batch lookup, the fast path |
| `POST /sql` | `{"query","params"}` — bound parameters, never spliced strings |
| `GET /graph` | Phase 3: tables, roles and FK-PK edges (declared, and discovered from the data) |
| `POST /context` | Phase 3: run a sub-query here and return its context: related rows and the keys in them |
| `POST /search` | Phase 3: search this agency's documents (BM25 + keys) and return the top k |
| `GET /doc/{id}` | Phase 3: one document's text and keys; `/doc/{id}/file` the original PDF or photo |

Without a valid `X-Node-Token`, queries run on a read-only SQLite connection,
so no query text can write — including forms that defeat a prefix check, such
as `WITH x AS (...) DELETE FROM ...`.

## If the tunnel fails

Always forward to `127.0.0.1`, never `localhost`. On Windows, ssh resolves
`localhost` to IPv6, the node listens on IPv4, and every tunnelled request
disconnects with `RemoteDisconnected`.

| Problem | Try |
|---|---|
| `ssh` not recognised | Settings → Apps → Optional features → OpenSSH Client |
| Campus Wi-Fi blocks ssh | Phone hotspot, or LocalTunnel below |
| Same room as the mediator | Skip tunnels: send `http://<your IPv4>:8001` |

```
ssh -R 80:127.0.0.1:8001 serveo.net                 # Serveo
npx localtunnel --port 8001 --local-host 127.0.0.1  # LocalTunnel (needs Node.js)
```

Check any of them with `smoke_test.py` before sending the URL on.
