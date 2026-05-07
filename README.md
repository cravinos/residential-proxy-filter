# Residential Proxy Filter

A small, single-file Python tool that takes a list of proxies, tests each one,
and writes out only the **residential** ones — dropping datacenter IPs, dead
proxies, and anything that doesn't match your filters (country, latency, etc.).

It works by routing a request through each proxy to [ip-api.com](https://ip-api.com),
which returns the exit IP's ASN/ISP info plus a `hosting` flag that flags
known datacenter ranges (AWS, GCP, OVH, Hetzner, DigitalOcean, etc.).

- Pure Python, one file.
- Runs on Windows, macOS, Linux.
- HTTP, HTTPS, SOCKS5 proxies. Auth supported.
- Concurrent testing with a thread pool.
- Free — no API key needed (ip-api.com free tier).

## Download (no Python required)

Prebuilt standalone binaries are attached to every release —
**[grab the latest from the Releases page](https://github.com/cravinos/residential-proxy-filter/releases/latest)**.

### GUI — paste-and-go (easiest)

| Platform | File |
|----------|------|
| Windows  | `proxy-filter-gui-windows.exe` |
| macOS    | `proxy-filter-gui-macos` |
| Linux    | `proxy-filter-gui-linux` |

Double-click to open. Paste your proxies into the textbox (or click "Load from file…"),
adjust settings, click **Filter Proxies**. Save the residential list with one click.

### CLI — for scripting / automation

| Platform | File |
|----------|------|
| Windows  | `proxy-filter-windows.exe` |
| macOS    | `proxy-filter-macos` |
| Linux    | `proxy-filter-linux` |

```bat
proxy-filter-windows.exe proxies.txt --country US
```

```bash
chmod +x proxy-filter-macos && ./proxy-filter-macos proxies.txt --country US
```

## Quick start (Windows, run from source)

1. Install Python 3.9+ from <https://www.python.org/downloads/> (check **"Add Python to PATH"** during install).
2. Download or clone this repo.
3. Drop your proxies into a file called `proxies.txt` (one per line).
4. Double-click `run.bat`, or from a terminal:

   ```bat
   run.bat proxies.txt
   ```

   First run installs `requests` + `PySocks` automatically.

## Quick start (macOS / Linux)

```bash
pip install -r requirements.txt
python proxy_filter.py proxies.txt
```

## Input formats

One proxy per line. Lines starting with `#` are ignored. Any of these work:

```
1.2.3.4:8080
1.2.3.4:8080:user:pass
user:pass@1.2.3.4:8080
http://user:pass@1.2.3.4:8080
socks5://1.2.3.4:1080
```

## Output

Three files are written to the current directory:

| File              | Contents                                              |
|-------------------|-------------------------------------------------------|
| `residential.txt` | Proxies that passed every filter (one per line)       |
| `rejected.txt`    | Proxies that were dropped                             |
| `report.json`     | Full per-proxy detail: ISP, ASN, country, latency, reason |

## Options

```
python proxy_filter.py proxies.txt [options]

  -o, --output PATH      Output file for kept proxies         (default: residential.txt)
      --rejected PATH    Output file for dropped proxies      (default: rejected.txt)
      --report PATH      JSON report path                     (default: report.json)
  -t, --threads N        Parallel test threads                (default: 10)
      --timeout SEC      Per-proxy timeout                    (default: 10)
  -p, --probes N         Probes per proxy, 1-10               (default: 10)
                         Latency reported as median across probes.
                         Bails after 3 consecutive failures.
      --country XX       Only keep this 2-letter country      (e.g. US, GB, CA)
      --max-latency MS   Drop proxies whose median latency exceeds this (ms)
      --min-success F    Drop proxies with success rate below this (0.0-1.0)
      --no-mobile        Exclude mobile-carrier exit IPs (kept by default)
      --quiet            Only show the summary at the end
```

### Examples

Keep only US residential proxies under 2 seconds:

```bash
python proxy_filter.py proxies.txt --country US --max-latency 2000
```

Run 30 concurrent tests with a tighter timeout:

```bash
python proxy_filter.py proxies.txt -t 30 --timeout 5
```

Strict residential only (drop mobile carriers):

```bash
python proxy_filter.py proxies.txt --no-mobile
```

## How "residential" is detected

For each proxy, the tool sends an HTTP request **through** the proxy to
ip-api.com, which returns details about the exit IP. A proxy is classified as:

- **datacenter** — ip-api.com's `hosting` flag is true (AWS, GCP, OVH, etc.) → dropped
- **mobile** — `mobile` flag is true (cellular carrier) → kept by default, drop with `--no-mobile`
- **residential** — neither flag → kept

This means rotating residential proxies are tested correctly: what matters is
the *exit IP* the target site actually sees, not the gateway you connect to.

## Notes

- ip-api.com's free tier allows 45 requests per minute **per source IP**. Since
  each lookup goes out through a different proxy, you have plenty of headroom
  unless many proxies share the same exit IP.
- The tool only reads the proxy list; it never uploads it anywhere except
  through the proxies themselves to do the lookup.
- `proxies.txt` and `*.proxies.txt` are gitignored so you won't accidentally
  commit credentials.

## License

MIT — see [LICENSE](LICENSE).
