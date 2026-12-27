"""Read the length-delimited fields used in Xray GeoIP and GeoSite lists."""
import ipaddress
import re


def number(data, pos):
    value = 0
    for shift in range(0, 70, 7):
        byte = data[pos]
        pos += 1
        value |= (byte & 127) << shift
        if byte < 128:
            return value, pos
    raise ValueError("Invalid varint")


def fields(data):
    pos = 0
    while pos < len(data):
        key, pos = number(data, pos)
        value, pos = number(data, pos)
        if key % 8 == 2:
            end = pos + value
            if end > len(data):
                raise ValueError("Truncated dataset")
            value = data[pos:end]
            pos = end
        elif key % 8:
            raise ValueError("Unexpected field type")
        yield key >> 3, value


def inspect_dat(kind, data):
    groups = {}
    coverage = {}
    for key, entry in fields(data):
        if key != 1:
            raise ValueError("Unexpected top-level field")
        items = list(fields(entry))
        name = dict(items)[1].decode().lower()
        if name in groups or not name:
            raise ValueError("Duplicate or empty group")
        rows = [dict(fields(v)) for k, v in items if k == 2]
        if not rows:
            raise ValueError("Empty group " + name)
        if kind == "geoip":
            nets = [ipaddress.ip_network((ipaddress.ip_address(r[1]), r.get(2, 0)), strict=False)
                    for r in rows]
            groups[name] = nets
            for version in (4, 6):
                coverage[f"{name}/v{version}"] = sum(
                    n.num_addresses for n in ipaddress.collapse_addresses(
                        n for n in nets if n.version == version))
        else:
            groups[name] = [(r.get(1, 0), r[2].decode()) for r in rows]
            if name in {"whitelist", "category-ru", "youtube", "telegram", "github", "private"}:
                coverage[name] = len(rows)
    return groups, coverage


def check_routes(profiles, datasets):
    sites = datasets["geosite"]
    ipsets = datasets["geoip"]

    def matches(rule, domain):
        kind, value = rule.split(":", 1)
        if kind == "geosite":
            patterns = sites[value]
        else:
            patterns = [({"domain": 2, "regexp": 1}[kind], value)]
        for t, pattern in patterns:
            if ((t == 0 and pattern in domain) or (t == 1 and re.search(pattern, domain)) or
                    (t == 2 and (domain == pattern or domain.endswith("." + pattern))) or
                    (t == 3 and domain == pattern)):
                return True
        return False

    for name in ("DEFAULT", "WHITELIST", "JSONSUB"):
        profile = profiles[name]
        if profile["RouteOrder"] != "block-proxy-direct" or profile["GlobalProxy"] != "true":
            raise ValueError("Unexpected fallback or priority")
        for action in ("Block", "Proxy", "Direct"):
            for value in profile[action + "Sites"] + profile[action + "Ip"]:
                kind, group = value.split(":", 1)
                if kind in datasets and not datasets[kind].get(group):
                    raise ValueError(value)
                if name == "JSONSUB":
                    raise ValueError("JSONSUB must not supply routing rules")
    default = profiles["DEFAULT"]
    for net in ("192.168.1.1", "10.0.0.1", "fd00::1"):
        if not any(ipaddress.ip_address(net) in n for n in ipsets["private"]):
            raise ValueError("Missing local route " + net)
    cases = {"gosuslugi.ru": "Direct", "2ip.ru": "Direct", "youtube.com": "Proxy",
             "t.me": "Proxy", "github.com": "Proxy", "twitch.tv": "Direct",
             "gql.twitch.tv": "Proxy", "ad.mail.ru": "Block", "mtalk.google.com": "Proxy",
             "alt1-mtalk.google.com": "Proxy", "happ-link-two.vercel.app": "Proxy",
             "telemetry.microsoft.com": "Block", "bn2wns1.wns.windows.com": "Direct"}
    for domain, expected in cases.items():
        result = next((a for a in ("Block", "Proxy", "Direct")
                       if any(matches(r, domain) for r in default[a + "Sites"])), None)
        if result != expected:
            raise ValueError(f"{domain}: expected {expected}, got {result}")
    for domain in ("lkfl2.nalog.ru", "lknpd.nalog.ru"):
        ipaddress.ip_address(default["DnsHosts"][domain])
    if not {"geoip:private", "geoip:direct"} <= set(default["DirectIp"]):
        raise ValueError("Missing direct ranges")
