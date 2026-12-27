#!/usr/bin/env python3
"""Compare public installations with the verified checkout, including clck.ru."""
import ipaddress
import json
import re
import time
from concurrent.futures import ThreadPoolExecutor
from html.parser import HTMLParser
from urllib.request import Request, urlopen

from update_geodata import ROOT, AUTO, require

HAPP = "https://happ-link-two.vercel.app/"
INCY = "https://incy-sigma.vercel.app/"
HIDDIFY = "https://hiddify-link.vercel.app/"
AGENT = "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/133.0.0.0 Safari/537.36"


def get(url, agent=AGENT):
    with urlopen(Request(url, headers={"User-Agent": agent}), timeout=20) as r:
        require(r.status == 200, url)
        return r.read(100000).decode(), r.headers, r.url


class Links(HTMLParser):
    def __init__(self):
        super().__init__()
        self.links = {}

    def handle_starttag(self, tag, attrs):
        values = dict(attrs)
        if tag == "a":
            self.links[values.get("id", values.get("download"))] = values.get("href")


def verify(client, base, short):
    page, _, final = get(base)
    require(final.rstrip("/") == base.rstrip("/"), "Wrong destination for " + client)
    if short != base:
        for agent in (AGENT, "Mozilla/5.0"):
            try:
                body, _, final = get(short, agent)
            except OSError:
                continue
            if final == short:
                continue
            require(final.rstrip("/") == base.rstrip("/") and page == body, "Wrong short link")
            break
        else:
            print("::warning::Проверьте старую ссылку clck.ru для " + client)
    parser = Links()
    parser.feed(page)
    path = "FoturVPN.json" if client == "HIDDIFY" else "DEFAULT.JSON"
    data, headers, _ = get(base + path)
    expected = json.loads((ROOT / client / path).read_text())
    require(headers.get("X-Fotur-Source") == "main", "Fallback active: " + client)
    require(headers.get_content_type() == "application/json" and json.loads(data) == expected,
            "Public JSON mismatch: " + client)
    if client == "HIDDIFY":
        require(headers.get_filename() == path and headers.get_content_disposition() == "attachment",
                "Wrong download name")
        require(parser.links.get(path) == "/" + path, "Missing download")
    else:
        require("fetch('/DEFAULT.JSON'" in page and "target.href" in page, "Missing live profile")
        require(headers.get("X-Fotur-Version") == expected["LastUpdated"], "Wrong release")
        if client == "INCY":
            require(parser.links["open"] == AUTO, "Incorrect automatic profile URL")
        else:
            require("location.replace(target.getAttribute('href'))" in page, "Happ redirect missing")
            output, h, _ = get(base + "ip")
            require("no-store" in h.get("Cache-Control", ""), "IP page cached")
            ipaddress.ip_address(re.search(r"<h1>([^<]+)</h1>", output).group(1))
    print("OK", client)


def check(params):
    for delay in (0, 20, 45, 90, 150, 240):
        time.sleep(delay)
        try:
            verify(*params)
            return
        except Exception as error:
            print(params[0], type(error).__name__, str(error)[:120], flush=True)
            if delay == 240:
                raise


if __name__ == "__main__":
    with ThreadPoolExecutor(3) as pool:
        list(pool.map(check, [("HAPP", HAPP, "https://clck.ru/3WZCbn"),
                              ("INCY", INCY, "https://clck.ru/3WZCd7"),
                              ("HIDDIFY", HIDDIFY, HIDDIFY)]))
