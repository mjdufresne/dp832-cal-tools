#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Michael DuFresne
# SPDX-License-Identifier: MIT
"""Long-run stability log for a Rigol DP832/DP832A channel vs a Fluke 8846A.

Holds one channel at a fixed DC voltage and samples, every --interval seconds:
the DP832's own readback and the 8846A reference. Appends CSV rows with
timestamps. Designed to run unattended for hours.

Robust to the 8846A's periodic blue-screen crash: if a Fluke read fails it logs
an empty reference, keeps logging the DP832 (which does not crash), and tries to
reconnect the meter on later samples. The DP832 uses a fresh connection per
sample (reliable); the 8846A is held on one session and reopened only on error.

Usage (typically backgrounded with nohup):
  python3 stability_log.py --dp832 <dp832-ip> --dmm <dmm-ip> \
      --channel 3 --volts 5 --interval 30 --hours 3 --out records/dp832a_ch3_stability.csv
"""

import argparse
import csv
import socket
import sys
import time
from datetime import datetime, timezone


def dp(host, port, cmd, read=True, timeout=5.0):
    """Send one SCPI command to the DP832 over a fresh connection and return its reply
    (or None when read is False). A per-command connection is reliable on the DP832."""
    c = socket.create_connection((host, port), timeout)
    try:
        c.sendall((cmd + "\n").encode("ascii"))
        if not read:
            return None
        c.settimeout(timeout)
        return c.recv(4096).decode("ascii", "replace").strip()
    finally:
        c.close()


class Dmm:
    """Held 8846A session with reconnect-on-error (it blue-screens)."""

    def __init__(self, host, port, timeout=8.0):
        """Record connection parameters; the socket is opened lazily on the first read."""
        self.host, self.port, self.timeout = host, port, timeout
        self._sock = None

    def _open(self):
        """Open the held socket and put the meter in remote DCV mode (*CLS/SYST:REM/FUNC)."""
        self._sock = socket.create_connection((self.host, self.port), self.timeout)
        for cmd in ("*CLS", "SYST:REM", 'FUNC "VOLT:DC"'):
            self._sock.sendall((cmd + "\n").encode("ascii"))
            time.sleep(0.15)

    def read(self):
        """Return a float reading, or None if the meter is unavailable."""
        for attempt in range(2):
            try:
                if self._sock is None:
                    self._open()
                self._sock.sendall(b"READ?\n")
                buf = bytearray()
                deadline = time.monotonic() + self.timeout
                while b"\n" not in buf:
                    if time.monotonic() > deadline:
                        raise TimeoutError
                    self._sock.settimeout(deadline - time.monotonic())
                    ch = self._sock.recv(4096)
                    if not ch:
                        raise ConnectionError
                    buf.extend(ch)
                return float(bytes(buf).split(b"\n", 1)[0].rstrip(b"\r")
                            .decode("ascii", "replace").split(",")[0])
            except Exception:
                self.close()  # drop the session; reopen next attempt/sample
        return None

    def close(self):
        """Return the meter to local (SYST:LOC) and close the held socket, if open."""
        if self._sock is not None:
            try:
                self._sock.sendall(b"SYST:LOC\n"); time.sleep(0.05)
                self._sock.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
            try:
                self._sock.close()
            except OSError:
                pass
            self._sock = None


def main():
    """Set up the channel, then sample the DP832 readback and the 8846A reference every
    --interval seconds for --hours, appending timestamped CSV rows; output off at end."""
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--dp832", required=True)
    ap.add_argument("--dmm", required=True)
    ap.add_argument("--dp832-port", type=int, default=5555)
    ap.add_argument("--dmm-port", type=int, default=3490)
    ap.add_argument("--channel", type=int, default=3, choices=(1, 2, 3))
    ap.add_argument("--volts", type=float, default=5.0)
    ap.add_argument("--ilimit", type=float, default=0.1)
    ap.add_argument("--interval", type=float, default=30.0)
    ap.add_argument("--hours", type=float, default=3.0)
    ap.add_argument("--out", default="dp832a_stability.csv")
    args = ap.parse_args()
    ch, host, port = args.channel, args.dp832, args.dp832_port

    # set up the channel
    dp(host, port, f":SOUR{ch}:VOLT {args.volts}", read=False)
    dp(host, port, f":SOUR{ch}:CURR {args.ilimit}", read=False)
    dp(host, port, f":OUTP CH{ch},ON", read=False)
    time.sleep(2.0)

    dmm = Dmm(args.dmm, args.dmm_port)
    end = time.monotonic() + args.hours * 3600.0
    n = 0
    v0 = None
    print(f"logging CH{ch} @ {args.volts} V to {args.out}; "
          f"interval {args.interval}s; ~{args.hours} h. Ctrl-C to stop.", flush=True)
    with open(args.out, "a", newline="") as fh:
        w = csv.writer(fh)
        if fh.tell() == 0:
            w.writerow(["iso_utc", "epoch", "elapsed_s", "set_v",
                        "dp832_v", "fluke_v", "dp832_i", "drift_mv_vs_first"])
        t_start = time.time()
        try:
            while time.monotonic() < end:
                t = time.time()
                try:
                    dv = dp(host, port, f":MEAS:VOLT? CH{ch}")
                    di = dp(host, port, f":MEAS:CURR? CH{ch}")
                except OSError:
                    dv, di = "", ""
                fv = dmm.read()
                ref = float(fv) if fv is not None else None
                if v0 is None and ref is not None:
                    v0 = ref
                drift = f"{(ref - v0) * 1000:.3f}" if (ref is not None and v0 is not None) else ""
                row = [datetime.now(timezone.utc).isoformat(timespec="seconds"),
                       f"{t:.1f}", f"{t - t_start:.0f}", f"{args.volts:g}",
                       dv, "" if fv is None else f"{fv:.6f}", di, drift]
                w.writerow(row); fh.flush()
                n += 1
                if n <= 3 or n % 20 == 0:
                    print(f"[{n}] dp832={dv} fluke={row[5] or 'crash'} drift={drift}mV",
                          flush=True)
                # sleep the remainder of the interval
                time.sleep(max(0.0, args.interval - (time.time() - t)))
        except KeyboardInterrupt:
            print("\nstopped by user", flush=True)
        finally:
            dmm.close()
            dp(host, port, f":OUTP CH{ch},OFF", read=False)
            print(f"done: {n} samples -> {args.out}; CH{ch} output OFF", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
