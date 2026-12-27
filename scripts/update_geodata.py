#!/usr/bin/env python3
"""Build a verified, reproducible release for all three clients."""
from __future__ import annotations

import argparse
import base64
import hashlib
import json
import re
import subprocess
import time
import zlib
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from urllib.request import urlopen

from geodata import inspect_dat, check_routes

ROOT = Path(__file__).resolve().parents[1]
CDN = "https://cdn.jsdelivr.net/gh/hydraponique/roscomvpn-"
AUTO = "incy://autorouting/onadd/https://incy-sigma.vercel.app/DEFAULT.JSON"
CLIENTS = ("HAPP", "INCY")


def require(ok, message):
    if not ok:
        raise ValueError(message)


def fetch(url, limit=8_000_000):
    for attempt in range(3):
        try:
            with urlopen(url, timeout=25) as response:
                data = response.read(limit + 1)
                require(response.status == 200 and 0 < len(data) <= limit, url)
                return data
        except OSError:
            if attempt == 2:
                raise
            time.sleep(2**attempt)


def latest(kind):
    result = subprocess.check_output(
        ["git", "ls-remote", "--tags", "https://github.com/hydraponique/roscomvpn-" + kind + ".git"],
        text=True, timeout=60)
    return max(re.findall(r"refs/tags/(\d{12})(?:\^\{\})?$", result, re.M))


def read_dat(kind, tag):
    require(re.fullmatch(r"\d{12}", tag), "Invalid tag")
    url = f"{CDN}{kind}@{tag}/release/{kind}.dat"
    data = fetch(url)
    digest = hashlib.sha256(data).hexdigest()
    require(fetch(url + ".sha256", 1024).decode().split()[0] == digest, f"Bad checksum {url}")
    parsed, coverage = inspect_dat(kind, data)
    return {"tag": tag, "sha256": digest, "coverage": coverage}, parsed


def text(obj):
    return json.dumps(obj, ensure_ascii=False, indent=2) + "\n"


def make_profile(name, cfg, policy, tags):
    filters = (["geosite:" + k for k in policy["blockSets"]] +
               ["domain:" + k for k in policy["blockDomains"]])
    profile = {"Name": cfg["Name"], **policy["common"], "UseChunkFiles": cfg["UseChunkFiles"],
               "Geoipurl": f"{CDN}geoip@{tags['geoip']}/release/geoip.dat",
               "Geositeurl": f"{CDN}geosite@{tags['geosite']}/release/geosite.dat",
               "DirectSites": cfg["DirectSites"], "DirectIp": cfg["DirectIp"],
               "ProxySites": cfg["ProxySites"], "ProxyIp": [],
               "BlockSites": filters if cfg["filter"] else [], "BlockIp": []}
    old = json.loads((ROOT / "HAPP" / (name + ".JSON")).read_text())
    stamp = old.pop("LastUpdated")
    profile["LastUpdated"] = stamp if old == profile else str(max(int(time.time()), int(stamp) + 1))
    return profile


def deeplink(client, profile):
    compact = json.dumps(profile, ensure_ascii=False, separators=(",", ":")).encode()
    return client.lower() + "://routing/onadd/" + base64.b64encode(compact).decode()


def hiddify(profile):
    # Hiddify 5.x imports RouteRule.writeToJson (Dart protobuf field numbers).
    # No settings, credentials, device ports, sharing preferences or personal profiles.
    rules = []

    def add(name, outbound, values):
        row = {"1": len(rules), "2": True, "3": "FoturVPN · " + name, "4": outbound}
        fields = {}
        for value in values:
            kind, key = value.split(":", 1)
            if kind in ("geosite", "geoip"):
                require(re.fullmatch("[a-z0-9-]+", key), key)
                fields.setdefault("5", []).append(f"{CDN}{kind}/release/sing-box/{key}.srs")
            else:
                fields.setdefault({"domain": "16", "regexp": "18"}[kind], []).append(key)
        require(fields, "Empty Hiddify rule")
        rules.append({**row, **dict(sorted(fields.items(), key=lambda item: int(item[0])))})

    blocks = profile["BlockSites"]
    add("реклама", 3, [s for s in blocks if s == "geosite:category-ads"])
    add("телеметрия и реклама Microsoft", 3, [s for s in blocks if s.startswith("domain:")])
    add("BitTorrent", 3, [s for s in blocks if s == "geosite:torrent"])
    add("через VPN", 0, profile["ProxySites"])
    add("напрямую", 1, profile["DirectSites"] + profile["DirectIp"])
    return {"1": rules}


def verify_srs(url):
    data = fetch(url)
    require(data[:3] == b"SRS" and data[3] in (1, 2, 3, 4), url)
    unpack = zlib.decompressobj()
    require(unpack.decompress(data[4:], 16_000_000) and unpack.eof and not unpack.unused_data, url)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--check", action="store_true", help="Verify committed outputs at locked tags")
    parser.add_argument("--locked", action="store_true", help="Rebuild using the tags in geodata.lock.json")
    parser.add_argument("--reviewed", action="store_true", help="Accept manually reviewed coverage change")
    args = parser.parse_args()
    policy = json.loads((ROOT / "policy.json").read_text())
    lockfile = ROOT / "geodata.lock.json"
    previous = json.loads(lockfile.read_text()) if lockfile.exists() else {}
    lock, datasets, outputs = {}, {}, {}
    for kind in ("geoip", "geosite"):
        tag = previous[kind]["tag"] if args.locked or args.check else latest(kind)
        lock[kind], datasets[kind] = read_dat(kind, tag)
        old = previous.get(kind, {})
        if old.get("tag") == tag:
            require(old["sha256"] == lock[kind]["sha256"], "Pinned dataset changed")
        if not args.reviewed:
            for k, n in old.get("coverage", {}).items():
                require(0.75 * n <= lock[kind]["coverage"].get(k, 0) <= 1.25 * n,
                        f"Review coverage change for {kind}:{k}")
        print(kind, tag, lock[kind]["coverage"])
    tags = {k: v["tag"] for k, v in lock.items()}
    profiles = {name: make_profile(name, cfg, policy, tags) for name, cfg in policy["profiles"].items()}
    check_routes(profiles, datasets)
    for name, profile in profiles.items():
        for client in CLIENTS:
            link = deeplink(client, profile)
            require(json.loads(base64.b64decode(link.split("/onadd/")[1], validate=True)) == profile, name)
            outputs[ROOT / client / (name + ".JSON")] = text(profile)
            outputs[ROOT / client / (name + ".DEEPLINK")] = link + "\n"
    outputs[ROOT / "INCY/DEFAULT.AUTO"] = AUTO + "\n"
    rules = hiddify(profiles["DEFAULT"])
    urls = {url for row in rules["1"] for url in row.get("5", [])}
    with ThreadPoolExecutor(5) as pool:
        list(pool.map(verify_srs, urls))
    outputs[ROOT / "HIDDIFY/FoturVPN.json"] = text(rules)
    outputs[lockfile] = text(lock)
    for path, content in outputs.items():
        if path.exists() and path.read_text() == content:
            continue
        require(not args.check, "Stale file: " + str(path.relative_to(ROOT)))
        path.write_text(content)
        print("Updated", path.relative_to(ROOT))


if __name__ == "__main__":
    main()
