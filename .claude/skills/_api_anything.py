"""Thin wrapper around the api-anything CLI (https://github.com/goodnight000/api-anything).

api-anything turns sites without public APIs into JSON reads (Airbnb search, Kayak route prices,
Google Flights, weather.gov, Wikivoyage, ...). Skills try it FIRST for anything it covers and fall
back to the Selenium Grid (`_selenium.create_driver()`) when an op is missing, fails, or doesn't
answer the question. See `_api_anything.md` for which ops to use for what, and their tested status.

CLI:
    python3.13 .claude/skills/_api_anything.py airbnb search "loc=Kailua-Kona, HI" \
        checkin=2027-03-31 checkout=2027-04-07 adults=3
    python3.13 .claude/skills/_api_anything.py kayak getRoutePrices origin=Seattle-SEA destination=Kona-KOA

Python:
    import sys; sys.path.insert(0, ".claude/skills")
    from _api_anything import call, airbnb_room_id
    res = call("airbnb", "search", {"loc": "Kailua-Kona, HI", "checkin": "2027-03-31",
                                    "checkout": "2027-04-07", "adults": 3})
    if res["ok"]:
        for s in res["data"]: print(airbnb_room_id(s["id"]), s["name"], s["price"], s["rating"])
    else:
        ...  # fall back to the Grid; res["class"] / res["reason"] say why

Every call returns a dict with at least {"ok": bool}. On failure "class" is one of api-anything's
classes (drift, auth, rate, input, ...) or "wrapper" for problems running the CLI itself.
"""

from __future__ import annotations

import base64
import json
import os
import shutil
import subprocess
import sys

# Pinned so a new npm release can't change behaviour (or ship something unexpected) underneath us.
# Bump deliberately after checking the changelog.
VERSION = os.environ.get("API_ANYTHING_VERSION", "0.8.0")

DEFAULT_HOME = os.path.join(os.path.expanduser("~"), ".api-anything")


def _env() -> dict:
    env = dict(os.environ)
    env.setdefault("API_ANYTHING_HOME", DEFAULT_HOME)
    # Never send our searches or learned ops to the shared public catalog.
    env.setdefault("API_ANYTHING_LOCAL_ONLY", "1")
    # No OS keyring in the containers; keep its session store as 0600 plaintext without warnings.
    env.setdefault("API_ANYTHING_PLAINTEXT", "1")
    env.setdefault("NO_UPDATE_NOTIFIER", "1")
    env.setdefault("npm_config_update_notifier", "false")
    return env


def call(site: str, op: str, args: dict | None = None, *, fields: list[str] | None = None,
         max_tier: int | None = None, timeout: int = 150) -> dict:
    """Run one api-anything read and return its parsed JSON result."""
    if not shutil.which("npx"):
        return {"ok": False, "class": "wrapper", "reason": "npx not found (needs Node >= 22.13)"}
    cmd = ["npx", "-y", f"api-anything@{VERSION}", "call", site, op]
    for k, v in (args or {}).items():
        if v is not None:
            cmd.append(f"{k}={v}")
    if fields:
        cmd += ["--fields", ",".join(fields)]
    if max_tier is not None:
        cmd += ["--max-tier", str(max_tier)]
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, env=_env())
    except subprocess.TimeoutExpired:
        return {"ok": False, "class": "wrapper", "reason": f"timed out after {timeout}s"}
    # The result is the first stdout line that parses as a JSON object; the rest is hints/notices.
    for line in proc.stdout.splitlines():
        line = line.strip()
        if line.startswith("{"):
            try:
                return json.loads(line)
            except json.JSONDecodeError:
                continue
    tail = (proc.stderr or proc.stdout or "").strip()[-500:]
    return {"ok": False, "class": "wrapper", "reason": f"no JSON result (exit {proc.returncode}): {tail}"}


def airbnb_room_id(listing_id: str) -> str:
    """Airbnb search returns base64 GraphQL ids ("DemandStayListing:<digits>"); return the digits."""
    try:
        return base64.b64decode(listing_id).decode().split(":", 1)[1]
    except Exception:
        return listing_id


def airbnb_url(listing_id: str, checkin: str | None = None, checkout: str | None = None,
               adults: int | None = None, children: int | None = None) -> str:
    url = f"https://www.airbnb.com/rooms/{airbnb_room_id(listing_id)}"
    q = [f"{k}={v}" for k, v in (("check_in", checkin), ("check_out", checkout),
                                  ("adults", adults), ("children", children)) if v]
    return url + ("?" + "&".join(q) if q else "")


if __name__ == "__main__":
    if len(sys.argv) < 3:
        print(__doc__)
        sys.exit(2)
    site, op, *rest = sys.argv[1:]
    kw = dict(a.split("=", 1) for a in rest if "=" in a and not a.startswith("--"))
    print(json.dumps(call(site, op, kw), indent=1, ensure_ascii=False))
