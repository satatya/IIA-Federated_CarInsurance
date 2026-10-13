"""Check an agency node end to end, locally or through a tunnel.

    python smoke_test.py http://localhost:8001 <token>
    python smoke_test.py https://<tunnel-url> <token>

Run the tunnel check before sending the URL to the mediator. Six passing lines
means any later failure is on the mediator's side, not this node's.
"""
import json
import sys
import time
import urllib.error
import urllib.request

if len(sys.argv) < 2:
    sys.exit(__doc__)
BASE = sys.argv[1].rstrip("/")
TOKEN = sys.argv[2] if len(sys.argv) > 2 else None
HEADERS = {
    "Content-Type": "application/json",
    "User-Agent": "iia-node-smoke-test",
    "bypass-tunnel-reminder": "1",          # LocalTunnel's interstitial skip
}


def call(path, body=None, raw=False):
    headers = dict(HEADERS, **({"X-Node-Token": TOKEN} if TOKEN else {}))
    req = urllib.request.Request(
        BASE + path, method="POST" if body else "GET", headers=headers,
        data=json.dumps(body).encode() if body else None)
    started = time.perf_counter()
    with urllib.request.urlopen(req, timeout=20) as resp:
        data = resp.read()
    ms = (time.perf_counter() - started) * 1000
    return (data.decode(errors="replace") if raw else json.loads(data)), ms


try:
    health, ms = call("/health")
    print(f"health    : {health}  [{ms:.0f} ms]")
    print("auth      :", call("/auth")[0])

    schema, _ = call("/schema")
    table = max(schema["tables"], key=lambda t: health["tables"].get(t, 0))
    spec = schema["tables"][table]
    columns = spec["columns"] if isinstance(spec, dict) else spec
    key = (spec.get("primary_key") or [columns[0]["name"]])[0] \
        if isinstance(spec, dict) else columns[0]["name"]
    print(f"schema    : {table} ({len(columns)} columns, key {key})")

    first, _ = call("/sql", {"query": f'SELECT "{key}" FROM "{table}" LIMIT 3'})
    if not first.get("success"):
        sys.exit(f"sql       : FAILED {first.get('error')}")
    keys = [r[key] for r in first["rows"]]

    bound, _ = call("/sql", {
        "query": f'SELECT COUNT(*) AS n FROM "{table}" WHERE "{key}" IN (:v0)',
        "params": {"v0": keys[0]}})
    if not bound.get("success") or bound["rows"][0]["n"] != 1:
        sys.exit(f"bound     : FAILED {bound}  "
                 f"(the node is not binding parameters; every mediator lookup "
                 f"would come back empty and be read as 'no record')")
    print(f"bound     : {bound['rows']} for {keys[0]}")

    batch, ms = call("/fetch", {"table": table, "column": key, "values": keys})
    if not batch.get("success") or len(batch["rows"]) != len(keys):
        sys.exit(f"batch     : FAILED {batch}")
    print(f"batch     : {len(batch['rows'])} rows for {len(keys)} keys [{ms:.0f} ms]")

    write, _ = call("/sql", {"query": f'DELETE FROM "{table}" WHERE 1=0'})
    print("write     :", write)

    page, _ = call("/", raw=True)
    print("dashboard :", "ok" if "agency node" in page else "NOT the dashboard: " + page[:70])

except urllib.error.HTTPError as e:
    sys.exit(f"HTTP {e.code} from {BASE}: the tunnel answered but the node did not. "
             f"Is the node running, and does the tunnel point at 127.0.0.1 and the right port?")
except (urllib.error.URLError, ConnectionError, TimeoutError) as e:
    sys.exit(f"Could not reach {BASE}: {e}\nIf this is a tunnel URL, check the tunnel "
             f"forwards to 127.0.0.1 (not localhost) and has not expired.")
except json.JSONDecodeError:
    sys.exit(f"{BASE} returned a web page instead of JSON. A tunnel service may be "
             f"showing its own page in front of the node.")
