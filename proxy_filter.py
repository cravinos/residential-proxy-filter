#!/usr/bin/env python3
"""
Residential Proxy Filter
------------------------
Tests a list of HTTP/HTTPS/SOCKS proxies, classifies each by ASN/ISP
(via ip-api.com), and writes a clean list of residential proxies.

Usage:
    python proxy_filter.py proxies.txt
    python proxy_filter.py proxies.txt -o residential.txt --country US -t 20
"""

import argparse
import concurrent.futures
import json
import sys
import time
from pathlib import Path
from urllib.parse import urlparse

try:
    import requests
except ImportError:
    print("Missing dependency 'requests'. Install with: pip install -r requirements.txt", file=sys.stderr)
    sys.exit(1)


LOOKUP_URL = (
    "http://ip-api.com/json/"
    "?fields=status,message,country,countryCode,regionName,city,"
    "isp,org,as,asname,mobile,proxy,hosting,query"
)


def parse_proxy(line):
    """Accepts these formats per line:
        host:port
        host:port:user:pass
        user:pass@host:port
        scheme://[user:pass@]host:port      (scheme = http, https, socks5)
    Returns dict or None if line is blank/comment/invalid.
    """
    line = line.strip()
    if not line or line.startswith("#"):
        return None

    if "://" in line:
        u = urlparse(line)
        if not u.hostname or not u.port:
            return None
        return {
            "scheme": u.scheme or "http",
            "user": u.username,
            "password": u.password,
            "host": u.hostname,
            "port": u.port,
            "raw": line,
        }

    if "@" in line:
        creds, hp = line.split("@", 1)
        if ":" not in creds or ":" not in hp:
            return None
        user, password = creds.split(":", 1)
        host, _, port = hp.rpartition(":")
        try:
            port = int(port)
        except ValueError:
            return None
        return {"scheme": "http", "user": user, "password": password,
                "host": host, "port": port, "raw": line}

    parts = line.split(":")
    if len(parts) == 2:
        host, port = parts
        try:
            return {"scheme": "http", "user": None, "password": None,
                    "host": host, "port": int(port), "raw": line}
        except ValueError:
            return None
    if len(parts) == 4:
        host, port, user, password = parts
        try:
            return {"scheme": "http", "user": user, "password": password,
                    "host": host, "port": int(port), "raw": line}
        except ValueError:
            return None
    return None


def proxy_url(p):
    auth = ""
    if p["user"]:
        auth = f"{p['user']}:{p['password'] or ''}@"
    return f"{p['scheme']}://{auth}{p['host']}:{p['port']}"


PROBES_MAX = 10


def test_proxy(p, timeout, probes=PROBES_MAX):
    """Hit ip-api.com THROUGH the proxy up to `probes` times (capped at PROBES_MAX).
    Sequential probes give honest latency. Bails out after 3 consecutive failures
    if nothing has succeeded yet, to avoid burning timeouts on dead proxies.
    """
    probes = max(1, min(int(probes), PROBES_MAX))
    url = proxy_url(p)
    proxies_dict = {"http": url, "https": url}

    latencies = []
    last_data = None
    last_error = None
    attempts = 0

    for i in range(probes):
        attempts += 1
        err = None
        try:
            r = requests.get(LOOKUP_URL, proxies=proxies_dict, timeout=timeout)
        except requests.exceptions.RequestException as e:
            err = type(e).__name__
        else:
            if r.status_code != 200:
                err = f"HTTP {r.status_code}"
            else:
                try:
                    data = r.json()
                except ValueError:
                    err = "invalid JSON"
                else:
                    if data.get("status") != "success":
                        err = data.get("message") or "lookup failed"
                    else:
                        latencies.append(int(r.elapsed.total_seconds() * 1000))
                        last_data = data
        if err:
            last_error = err
            if i >= 2 and not latencies:
                break

    if not latencies:
        return {"ok": False, "error": last_error or "all probes failed",
                "attempts": attempts, "succeeded": 0}

    s = sorted(latencies)
    median = s[len(s) // 2]
    return {
        "ok": True,
        "data": last_data,
        "attempts": attempts,
        "succeeded": len(latencies),
        "success_rate": len(latencies) / attempts,
        "min_ms": s[0],
        "max_ms": s[-1],
        "median_ms": median,
        "mean_ms": sum(latencies) // len(latencies),
        "latency_ms": median,
    }


def classify(data, allow_mobile):
    """Returns 'datacenter', 'mobile', or 'residential'."""
    if data.get("hosting"):
        return "datacenter"
    if data.get("mobile"):
        return "mobile" if allow_mobile else "datacenter"
    return "residential"


def main():
    ap = argparse.ArgumentParser(
        description="Filter residential proxies from a list (uses ip-api.com).",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=(
            "Input formats (one per line):\n"
            "  host:port\n"
            "  host:port:user:pass\n"
            "  user:pass@host:port\n"
            "  http://user:pass@host:port\n"
            "  socks5://host:port\n"
        ),
    )
    ap.add_argument("input", help="Path to proxy list file")
    ap.add_argument("-o", "--output", default="residential.txt",
                    help="Output file for residential proxies (default: residential.txt)")
    ap.add_argument("--rejected", default="rejected.txt",
                    help="Output file for rejected proxies (default: rejected.txt)")
    ap.add_argument("--report", default="report.json",
                    help="JSON report path (default: report.json)")
    ap.add_argument("-t", "--threads", type=int, default=10,
                    help="Parallel test threads (default: 10)")
    ap.add_argument("--timeout", type=int, default=10,
                    help="Per-proxy timeout in seconds (default: 10)")
    ap.add_argument("--country",
                    help="Only keep proxies in this 2-letter country code (e.g. US, GB)")
    ap.add_argument("--max-latency", type=int,
                    help="Drop proxies whose median latency exceeds this (ms)")
    ap.add_argument("-p", "--probes", type=int, default=PROBES_MAX,
                    help=f"Probes per proxy, 1-{PROBES_MAX} (default: {PROBES_MAX}). "
                         "Latency reported as median across probes.")
    ap.add_argument("--min-success", type=float, default=0.0,
                    help="Drop proxies with success rate below this (0.0-1.0). "
                         "Default 0.0 = keep any proxy that succeeds at least once.")
    ap.add_argument("--no-mobile", action="store_true",
                    help="Exclude mobile-carrier exit IPs (kept by default)")
    ap.add_argument("--quiet", action="store_true",
                    help="Suppress per-proxy output, show only summary")
    args = ap.parse_args()
    args.probes = max(1, min(args.probes, PROBES_MAX))

    in_path = Path(args.input)
    if not in_path.exists():
        print(f"Input file not found: {in_path}", file=sys.stderr)
        sys.exit(1)

    lines = in_path.read_text(encoding="utf-8").splitlines()
    proxies = [p for p in (parse_proxy(line) for line in lines) if p]
    if not proxies:
        print("No valid proxies parsed from input.", file=sys.stderr)
        sys.exit(1)
    print(f"Loaded {len(proxies)} proxies from {in_path}  (probes={args.probes})\n")

    results = []
    start = time.time()
    with concurrent.futures.ThreadPoolExecutor(max_workers=args.threads) as ex:
        futs = {ex.submit(test_proxy, p, args.timeout, args.probes): p for p in proxies}
        for i, fut in enumerate(concurrent.futures.as_completed(futs), 1):
            p = futs[fut]
            res = fut.result()
            results.append((p, res))
            if args.quiet:
                continue
            tag = "OK  " if res["ok"] else "DEAD"
            if res["ok"]:
                d = res["data"]
                kind = classify(d, allow_mobile=not args.no_mobile)
                line = (f"[{i:>4}/{len(proxies)}] {tag} {kind:<11} "
                        f"{d.get('countryCode','??')} "
                        f"{res['median_ms']:>5}ms "
                        f"({res['succeeded']:>2}/{res['attempts']:<2})  "
                        f"{p['host']}:{p['port']}  "
                        f"{(d.get('isp') or '')[:50]}")
            else:
                line = (f"[{i:>4}/{len(proxies)}] {tag}                       "
                        f"({0:>2}/{res.get('attempts',0):<2})  "
                        f"{p['host']}:{p['port']}  ({res['error']})")
            print(line)

    elapsed = time.time() - start

    keep, reject, report = [], [], []
    counts = {"residential": 0, "mobile": 0, "datacenter": 0,
              "country_filtered": 0, "latency_filtered": 0,
              "success_filtered": 0, "dead": 0}

    for p, res in results:
        entry = {"proxy": p["raw"], "ok": res["ok"]}
        if not res["ok"]:
            entry["reason"] = res["error"]
            entry["attempts"] = res.get("attempts", 0)
            entry["succeeded"] = 0
            counts["dead"] += 1
            reject.append(p["raw"])
            report.append(entry)
            continue

        d = res["data"]
        kind = classify(d, allow_mobile=not args.no_mobile)
        entry.update({
            "kind": kind,
            "country": d.get("countryCode"),
            "city": d.get("city"),
            "isp": d.get("isp"),
            "asn": d.get("as"),
            "exit_ip": d.get("query"),
            "attempts": res["attempts"],
            "succeeded": res["succeeded"],
            "success_rate": round(res["success_rate"], 3),
            "median_ms": res["median_ms"],
            "min_ms": res["min_ms"],
            "max_ms": res["max_ms"],
            "mean_ms": res["mean_ms"],
        })

        if kind == "datacenter":
            entry["reason"] = "hosting/datacenter ASN"
            counts["datacenter"] += 1
            reject.append(p["raw"])
        elif args.country and (d.get("countryCode") or "").upper() != args.country.upper():
            entry["reason"] = f"country {d.get('countryCode')} != {args.country.upper()}"
            counts["country_filtered"] += 1
            reject.append(p["raw"])
        elif args.max_latency and res["median_ms"] > args.max_latency:
            entry["reason"] = f"median {res['median_ms']}ms > {args.max_latency}ms"
            counts["latency_filtered"] += 1
            reject.append(p["raw"])
        elif args.min_success > 0 and res["success_rate"] < args.min_success:
            entry["reason"] = f"success {res['success_rate']:.0%} < {args.min_success:.0%}"
            counts["success_filtered"] += 1
            reject.append(p["raw"])
        else:
            counts[kind] += 1
            keep.append(p["raw"])
        report.append(entry)

    Path(args.output).write_text(("\n".join(keep) + "\n") if keep else "", encoding="utf-8")
    Path(args.rejected).write_text(("\n".join(reject) + "\n") if reject else "", encoding="utf-8")
    Path(args.report).write_text(json.dumps(report, indent=2), encoding="utf-8")

    bar = "=" * 60
    print(f"\n{bar}\nDone in {elapsed:.1f}s\n{bar}")
    print(f"  Residential kept   : {counts['residential']:>5}")
    print(f"  Mobile kept        : {counts['mobile']:>5}")
    print(f"  Datacenter dropped : {counts['datacenter']:>5}")
    if args.country:
        print(f"  Country filtered   : {counts['country_filtered']:>5}")
    if args.max_latency:
        print(f"  Latency filtered   : {counts['latency_filtered']:>5}")
    if args.min_success > 0:
        print(f"  Success filtered   : {counts['success_filtered']:>5}")
    print(f"  Dead / errored     : {counts['dead']:>5}")
    print(f"\n  -> {args.output}    ({len(keep)} proxies)")
    print(f"  -> {args.rejected}    ({len(reject)} proxies)")
    print(f"  -> {args.report}")


if __name__ == "__main__":
    main()
