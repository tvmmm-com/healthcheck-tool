#!/usr/bin/env python3
"""healthcheck-tool: a small, dependency-free health-check and
self-healing watchdog for your own services.

What it does:
- HTTP health checks and TCP port probes on an interval
- exponential backoff between failed checks, so a struggling service
  (or a rate-limited endpoint) is never hammered
- optional self-healing: run an operator-supplied restart command
  after N consecutive failures, still backing off between attempts
- liveness by port probe instead of `pgrep -f`, whose pattern can match
  the wrapper process running your own check command and report a dead
  service as alive

Everything is configured with CLI flags or environment variables.
No accounts, tokens, or hostnames are baked in.
"""
from __future__ import annotations

import argparse
import os
import socket
import subprocess
import sys
import time
import urllib.request
from typing import Callable, Iterator, Optional

CheckFn = Callable[[], bool]
RestartFn = Callable[[], bool]


def backoff_delays(base: float = 5.0, cap: float = 300.0,
                   factor: float = 2.0) -> Iterator[float]:
    """Yield base, base*factor, ... capped at `cap`.

    Retrying a failing dependency on a fixed short interval keeps the
    failure (and any rate limit) alive; exponential backoff lets it
    recover while still checking regularly.
    """
    if base <= 0 or cap <= 0 or factor < 1:
        raise ValueError("base and cap must be > 0, factor must be >= 1")
    delay = base
    while True:
        yield min(delay, cap)
        delay *= factor


def port_alive(host: str, port: int, timeout: float = 2.0) -> bool:
    """True if a TCP connection to host:port succeeds.

    Probing the port is more reliable than matching process names:
    inside wrapped environments (SSH/proot wrappers, CI runners) the
    wrapper's command line contains your whole check command, so a
    `pgrep -f <pattern>` check matches itself and always says "alive".
    """
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except OSError:
        return False


def http_ok(url: str, timeout: float = 10.0) -> bool:
    """True if GET url returns a 2xx/3xx status."""
    try:
        req = urllib.request.Request(
            url, headers={"User-Agent": "healthcheck-tool"})
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return 200 <= resp.status < 400
    except Exception:
        return False


def run_restart(cmd: str, timeout: float = 120.0) -> bool:
    """Run an operator-supplied restart command; True on exit code 0.

    The command comes from the operator's own CLI flag / environment,
    e.g. `systemctl restart my-service` or `docker compose restart app`.
    """
    print(f"[healthcheck] running restart command: {cmd}", flush=True)
    try:
        result = subprocess.run(cmd, shell=True, timeout=timeout)
    except (OSError, subprocess.TimeoutExpired) as exc:
        print(f"[healthcheck] restart command failed: {exc}", flush=True)
        return False
    ok = result.returncode == 0
    print(f"[healthcheck] restart command exited {result.returncode}",
          flush=True)
    return ok


def watch(check: CheckFn, *, interval: float = 60.0,
          max_failures: int = 0, restart_after: int = 0,
          restart: Optional[RestartFn] = None,
          base_delay: float = 5.0, cap_delay: float = 300.0,
          sleep: Callable[[float], None] = time.sleep,
          max_checks: int = 0) -> int:
    """Run `check` in a loop until it recovers-and-runs or gives up.

    - Healthy: wait `interval` seconds between checks.
    - Failing: wait with exponential backoff (base_delay -> cap_delay).
    - If `restart` is set and `restart_after` > 0, invoke it every
      `restart_after` consecutive failures (3, 6, 9, ...), so restart
      attempts themselves are spaced by the backoff, never a tight loop.
    - Returns 1 after `max_failures` consecutive failures (0 = never
      give up), or 0 when `max_checks` checks have run (test/CI aid).
    """
    failures = 0
    checks = 0
    delays = backoff_delays(base_delay, cap_delay)
    while True:
        checks += 1
        if check():
            if failures:
                print(f"[healthcheck] recovered after {failures} failures",
                      flush=True)
            failures = 0
            delays = backoff_delays(base_delay, cap_delay)
            if max_checks and checks >= max_checks:
                return 0
            sleep(interval)
            continue

        failures += 1
        if restart is not None and restart_after > 0 \
                and failures % restart_after == 0:
            print(f"[healthcheck] {failures} consecutive failures, "
                  "attempting restart", flush=True)
            restart()
        if max_failures and failures >= max_failures:
            print(f"[healthcheck] giving up after {failures} failures",
                  flush=True)
            return 1
        if max_checks and checks >= max_checks:
            return 0
        wait = next(delays)
        print(f"[healthcheck] check failed ({failures}), "
              f"retry in {wait:.0f}s", flush=True)
        sleep(wait)


def _parse_tcp(value: str) -> tuple[str, int]:
    host, sep, port = value.rpartition(":")
    if not sep or not host:
        raise argparse.ArgumentTypeError(
            f"expected HOST:PORT, got {value!r}")
    try:
        return host, int(port)
    except ValueError:
        raise argparse.ArgumentTypeError(
            f"port must be a number, got {value!r}") from None


def main(argv=None) -> int:
    p = argparse.ArgumentParser(
        description="Health-check and self-healing watchdog "
                    "for your own services.")
    sub = p.add_subparsers(dest="cmd", required=True)

    c = sub.add_parser("check-url", help="one HTTP health check")
    c.add_argument("url", nargs="?",
                   default=os.environ.get("HEALTHCHECK_URL", ""))
    c.add_argument("--timeout", type=float, default=10.0)

    cp = sub.add_parser("check-port", help="one TCP liveness probe")
    cp.add_argument("host")
    cp.add_argument("port", type=int)
    cp.add_argument("--timeout", type=float, default=2.0)

    w = sub.add_parser("watch", help="loop health checks with backoff "
                                     "and optional restart")
    target = w.add_mutually_exclusive_group()
    target.add_argument("--url",
                        default=os.environ.get("HEALTHCHECK_URL", ""),
                        help="HTTP(S) URL to check")
    target.add_argument("--tcp", type=_parse_tcp, metavar="HOST:PORT",
                        help="TCP endpoint to probe")
    w.add_argument("--interval", type=float, default=60.0,
                   help="seconds between healthy checks (default 60)")
    w.add_argument("--max-failures", type=int, default=0,
                   help="give up after N consecutive failures (0 = never)")
    w.add_argument("--restart-cmd",
                   default=os.environ.get("HEALTHCHECK_RESTART_CMD", ""),
                   help="command to run to restart the service, "
                        "e.g. 'systemctl restart my-service'")
    w.add_argument("--restart-after", type=int, default=3,
                   help="run the restart command every N consecutive "
                        "failures (default 3)")
    w.add_argument("--base-delay", type=float, default=5.0,
                   help="first retry delay in seconds (default 5)")
    w.add_argument("--cap-delay", type=float, default=300.0,
                   help="maximum retry delay in seconds (default 300)")

    args = p.parse_args(argv)

    if args.cmd == "check-url":
        if not args.url:
            p.error("give a URL or set HEALTHCHECK_URL")
        ok = http_ok(args.url, timeout=args.timeout)
        print("ok" if ok else "failed")
        return 0 if ok else 1

    if args.cmd == "check-port":
        alive = port_alive(args.host, args.port, timeout=args.timeout)
        print("alive" if alive else "down")
        return 0 if alive else 1

    if args.cmd == "watch":
        if args.tcp:
            host, port = args.tcp
            check: CheckFn = lambda: port_alive(host, port)  # noqa: E731
            label = f"tcp {host}:{port}"
        elif args.url:
            check = lambda: http_ok(args.url)  # noqa: E731
            label = args.url
        else:
            p.error("give --url / HEALTHCHECK_URL or --tcp HOST:PORT")
        restart = None
        if args.restart_cmd:
            cmd = args.restart_cmd
            restart = lambda: run_restart(cmd)  # noqa: E731
        print(f"[healthcheck] watching {label} "
              f"(interval {args.interval:.0f}s)", flush=True)
        try:
            return watch(check, interval=args.interval,
                         max_failures=args.max_failures,
                         restart_after=args.restart_after,
                         restart=restart,
                         base_delay=args.base_delay,
                         cap_delay=args.cap_delay)
        except KeyboardInterrupt:
            print("[healthcheck] stopped", flush=True)
            return 0
    return 2


if __name__ == "__main__":
    sys.exit(main())
