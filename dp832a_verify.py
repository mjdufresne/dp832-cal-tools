#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Michael DuFresne
# SPDX-License-Identifier: MIT
"""Read-only DC-voltage accuracy check for a Rigol DP832/DP832A against a
reference bench DMM (Fluke 8846A).

This steps one DP832 channel through a list of DC voltage setpoints and, at
each point, records three numbers: the commanded setpoint, the DP832's own
measured readback, and the reference DMM's reading. It prints a table with the
DP832-vs-DMM error so you can judge the supply's output accuracy and whether
the (unverified) fine readback resolution is trustworthy.

SAFETY / SCOPE
  * This is a VERIFICATION tool, not a calibration tool. It NEVER writes
    calibration constants and never sends :CALibration / :PROJect / :SYSTem
    writes. It only sets output voltage + current limit, turns the output on
    and off, and reads measurements. Compare with github.com/stupid-beard/
    dp832cal, which is a DESTRUCTIVE full-calibration script.
  * It drives DC VOLTAGE only. For a voltage check the DMM leads sit directly
    across the channel output (high-impedance), so no appreciable current
    flows. Do NOT use this for current verification (that needs a known load).
  * The DP832 on old firmware (e.g. 00.01.04) can be fragile over SCPI. To
    stay gentle: one fresh TCP connection per command, a settle delay after
    each setpoint, only core SOURce/OUTPut/MEASure commands, and no :DISPlay
    or other exotic writes. Ctrl-C turns the output off and exits cleanly.

TRANSPORTS (both are plain stdlib raw SCPI sockets; no third-party deps)
  * DP832  -> raw SCPI socket, default TCP 5555.
  * 8846A  -> raw SCPI socket, default TCP 3490. First make LAN the ACTIVE
    remote interface on the meter: front panel PORT IF -> SELECT PORT -> LAN.
    Only one of RS232C / IEEE488 / LAN can be active at a time, so having a
    network IP alone is not enough. The SCPI socket defaults to port 3490 and
    needs no login (the login prompt on telnet port 23 is a separate admin
    interface). Per the Fluke 8845A/8846A Programmer's Manual.

USAGE
  # Just prove connectivity, change nothing:
  python3 dp832a_verify.py --dp832 <dp832-ip> --dmm <dmm-ip> --idn-only

  # Verify CH1 at a few setpoints (output is enabled during the sweep):
  python3 dp832a_verify.py --dp832 <dp832-ip> --dmm <dmm-ip> \
      --channel 1 --volts 1,5,10,20,30 --ilimit 0.10
"""

import argparse
import socket
import sys
import time


# ---------------------------------------------------------------------------
# DP832: raw SCPI over TCP (stdlib only), one connection per command.
# ---------------------------------------------------------------------------
class RawScpi:
    """DP832 raw SCPI over TCP, opening a fresh connection per command.

    One connection per transaction keeps things gentle on fragile DP832 firmware
    (no long-held session to wedge).
    """

    def __init__(self, host, port=5555, timeout=5.0):
        self.host = host
        self.port = port
        self.timeout = timeout

    def _txn(self, command, expect_reply):
        """Open a fresh socket, send one command, and (if expect_reply) return its
        single-line reply. The connection closes when the block exits."""
        with socket.create_connection((self.host, self.port), self.timeout) as c:
            c.sendall((command + "\n").encode("ascii"))
            if not expect_reply:
                return None
            buf = bytearray()
            deadline = time.monotonic() + self.timeout
            while b"\n" not in buf:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise TimeoutError(f"no reply to {command!r}")
                c.settimeout(remaining)
                chunk = c.recv(4096)
                if not chunk:
                    break
                buf.extend(chunk)
            return bytes(buf).split(b"\n", 1)[0].rstrip(b"\r").decode("ascii", "replace")

    def write(self, command):
        """Send one command; no reply is read."""
        self._txn(command, expect_reply=False)

    def query(self, command):
        """Send one query and return its single-line reply."""
        return self._txn(command, expect_reply=True)


# ---------------------------------------------------------------------------
# 8846A: single-session SCPI socket. The Fluke 8846A allows only ONE socket
# connection at a time and refuses/resets rapid reconnects, so we hold one
# connection for the whole run, reconnect with a backoff only if it drops, and
# close it cleanly at the end. Default port 3490; LAN must be the active remote
# interface (PORT IF -> SELECT PORT -> LAN).
# ---------------------------------------------------------------------------
class DmmSocket:
    """One held SCPI socket to the Fluke 8846A, reopened only on error.

    The 8846A allows a single connection at a time and resets rapid reconnects,
    so the session is held for the whole run and closed cleanly at the end.
    """

    def __init__(self, host, port, timeout=8.0, retry_wait=4.0, retries=3):
        self.host = host
        self.port = port
        self.timeout = timeout
        self.retry_wait = retry_wait
        self.retries = retries
        self._sock = None
        self._open()

    def _open(self):
        """Connect (with retries/backoff) and set remote DCV mode once per connection."""
        last = None
        for attempt in range(self.retries):
            if attempt:
                time.sleep(self.retry_wait)
            try:
                self._sock = socket.create_connection(
                    (self.host, self.port), self.timeout)
                # The 8846A rejects triggered reads (READ?) in local mode with
                # "+550 Command not allowed in local", so go remote and select
                # DCV once per connection.
                for cmd in ("*CLS", "SYST:REM", 'FUNC "VOLT:DC"'):
                    self._sock.sendall((cmd + "\n").encode("ascii"))
                    time.sleep(0.15)
                return
            except OSError as exc:
                last = exc
        raise SystemExit(
            f"cannot open the 8846A socket at {self.host}:{self.port} "
            f"after {self.retries} tries: {last}\n"
            "Check LAN is the active remote interface (PORT IF -> SELECT PORT "
            "-> LAN). If it keeps refusing/resetting, its single socket is "
            "wedged by a prior session: re-select LAN or power-cycle the meter."
        )

    def _reopen(self):
        """Drop the current socket and open a fresh held session (after an error)."""
        try:
            self._sock.close()
        except OSError:
            pass
        time.sleep(self.retry_wait)
        self._open()

    def query(self, command, _retry=True):
        """Send a query and return its reply, reopening the session once on a drop."""
        try:
            self._sock.sendall((command + "\n").encode("ascii"))
            buf = bytearray()
            deadline = time.monotonic() + self.timeout
            while b"\n" not in buf:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise TimeoutError(f"no reply to {command!r}")
                self._sock.settimeout(remaining)
                chunk = self._sock.recv(4096)
                if not chunk:
                    raise ConnectionError("meter closed the connection")
                buf.extend(chunk)
            return bytes(buf).split(b"\n", 1)[0].rstrip(b"\r").decode("ascii", "replace")
        except (ConnectionError, OSError):
            if _retry:
                self._reopen()
                return self.query(command, _retry=False)
            raise

    def close(self):
        """Return the meter to local (SYST:LOC) and close the socket cleanly."""
        if self._sock is None:
            return
        try:
            self._sock.sendall(b"SYST:LOC\n")  # hand control back to the panel
        except OSError:
            pass
        try:
            self._sock.shutdown(socket.SHUT_RDWR)
        except OSError:
            pass
        try:
            self._sock.close()
        except OSError:
            pass
        self._sock = None


def parse_volts(text):
    """Parse a comma-separated list of setpoint voltages into a list of floats."""
    out = []
    for piece in text.split(","):
        piece = piece.strip()
        if piece:
            out.append(float(piece))
    if not out:
        raise argparse.ArgumentTypeError("no voltages given")
    return out


def main():
    """Identify both instruments, sweep the channel through the setpoints, and print
    the DP832-vs-reference error table. Read-only: never writes calibration."""
    ap = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    ap.add_argument("--dp832", required=True, help="DP832 host/IP")
    ap.add_argument("--dmm", required=True, help="Fluke 8846A host/IP")
    ap.add_argument("--dp832-port", type=int, default=5555)
    ap.add_argument("--dmm-port", type=int, default=3490,
                    help="8846A SCPI socket port (default 3490)")
    ap.add_argument("--channel", type=int, default=1, choices=(1, 2, 3))
    ap.add_argument("--volts", type=parse_volts, default=[1, 5, 10],
                    help="comma-separated setpoints, e.g. 1,5,10,20,30")
    ap.add_argument("--ilimit", type=float, default=0.10,
                    help="current limit in A during the check (default 0.10)")
    ap.add_argument("--settle", type=float, default=1.5,
                    help="seconds to wait after each setpoint (default 1.5)")
    ap.add_argument("--gap", type=float, default=0.3,
                    help="seconds between SCPI commands to the DP832 (default 0.3)")
    ap.add_argument("--idn-only", action="store_true",
                    help="identify both instruments and exit, changing nothing")
    args = ap.parse_args()

    ch = args.channel
    psu = RawScpi(args.dp832, args.dp832_port)

    def step(fn, *a):
        time.sleep(args.gap)
        return fn(*a)

    # DP832 first (cheap, per-command connections). Only after it is confirmed
    # reachable do we open the 8846A's single, finicky socket.
    try:
        psu_idn = psu.query("*IDN?")
    except OSError as exc:
        raise SystemExit(f"cannot reach DP832 at {args.dp832}: {exc}")

    dmm = DmmSocket(args.dmm, args.dmm_port)
    try:
        dmm_idn = dmm.query("*IDN?")
        print(f"DP832 : {psu_idn}")
        print(f"DMM   : {dmm_idn}")
        if "DP83" not in psu_idn.upper():
            print("WARNING: DP832 IDN unexpected; aborting.", file=sys.stderr)
            return 1
        dmm_up = dmm_idn.upper()
        if not any(tag in dmm_up for tag in ("8846", "FLUKE", "34401")):
            # The 8846A can run in Agilent 34401A emulation mode, which reports
            # a 34401A identity; that is fine. Warn only if it looks like neither.
            print("WARNING: DMM IDN is neither a Fluke 8846A nor a 34401A; "
                  "continue only if intended.", file=sys.stderr)
        if args.idn_only:
            return 0

        print(f"\nChannel CH{ch}  |  current limit {args.ilimit} A  |  "
              f"setpoints {args.volts} V")
        print(f"Make sure the DMM leads are across CH{ch} OUTPUT; "
              "the output will be enabled.\n")

        rows = []
        try:
            step(psu.write, f":SOUR{ch}:CURR {args.ilimit}")
            step(psu.write, f":SOUR{ch}:VOLT {args.volts[0]}")
            step(psu.write, f":OUTP CH{ch},ON")
            time.sleep(args.settle)

            for v in args.volts:
                step(psu.write, f":SOUR{ch}:VOLT {v}")
                time.sleep(args.settle)
                rb = float(step(psu.query, f":MEAS:VOLT? CH{ch}"))
                ref = float(dmm.query("READ?").split(",")[0])
                err_mv = (rb - ref) * 1000.0
                err_pct = (rb - ref) / ref * 100.0 if ref else float("nan")
                rows.append((v, rb, ref, err_mv, err_pct))
        finally:
            try:
                step(psu.write, f":OUTP CH{ch},OFF")
            except OSError:
                print("WARNING: could not confirm output OFF — check the supply.",
                      file=sys.stderr)

        print(f"{'set V':>8} {'DP832 V':>10} {'8846A V':>12} "
              f"{'err mV':>9} {'err %':>8}")
        print("-" * 52)
        for v, rb, ref, err_mv, err_pct in rows:
            print(f"{v:8.3f} {rb:10.4f} {ref:12.6f} {err_mv:9.2f} {err_pct:8.3f}")
        return 0
    finally:
        dmm.close()


if __name__ == "__main__":
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        print("\naborted; attempting to leave output OFF", file=sys.stderr)
        sys.exit(130)
