#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Michael DuFresne
# SPDX-License-Identifier: MIT
"""Calibrate a Rigol DP832/DP832A channel against a Fluke 8846A.

Modes:
  --mode voltage  (default)  output DAC-V + readback ADC-V. DMM leads across the
                             channel OUTPUT terminals.
  --mode current             output DAC-I + readback ADC-I. DMM in series on its
                             10 A / LO terminals (the meter is the load); the
                             channel runs in CC.

Uses the DP832 :CALibration SCPI interface (reverse-engineered in
github.com/stupid-beard/dp832cal) with the 8846A as the reference meter.

===========================  READ THIS  ====================================
* VOLTAGE mode CLEARS the whole channel's cal (:CAL:Clear CHn,ALL) at the start
  -- so do voltage FIRST, then current. CURRENT mode does NOT clear (it would
  wipe the voltage cal); it calibrates the current tables on top.
* Clearing is recoverable: a cleared cal is only persisted by :CAL:End, so if a
  run looks wrong POWER-CYCLE the DP832 BEFORE COMMITTING to restore the saved
  calibration.
* Default: run but DO NOT commit. The new cal is active in RAM so you can eyeball
  it; a power-cycle reverts it. Re-run with --commit to write it permanently.
* After any commit the previous cal for that channel/table is gone (only another
  calibration replaces it). Verify BEFORE committing.
* CURRENT wiring: DMM in DC-Current mode on the 10 A input, in series -- the
  channel's output drives current through the meter (CC mode). Nothing else on
  those terminals.
============================================================================

Examples:
  python3 dp832_calibrate.py --dp832 <dp832-ip> --dmm <dmm-ip> --channel 1
  python3 dp832_calibrate.py --dp832 <dp832-ip> --dmm <dmm-ip> --channel 1 --mode current
  ... add --commit to persist.
"""

import argparse
import socket
import sys
import time
from datetime import date

# Calibration point tables, verbatim from dp832cal (cal/DP832Cal.py).
CH12_DACV = [0.2, 0.5, 1.2, 2, 3.2, 4.1, 5.2, 6.9, 7.5, 8.7, 10.1, 11.8, 12.6,
             13.5, 15, 15.8, 16.5, 17.3, 18.5, 19.1, 19.9, 20.2, 20.8, 21.8,
             22.4, 22.7, 23.9, 24.3, 25.7, 26.9, 27.9, 28.5, 28.9, 29.8, 30.2, 32]
CH12_ADCV = [0, 0.05, 0.1, 0.5, 1, 5, 10, 12.8, 20, 30, 32]
CH12_DACI = [0.1, 0.25, 0.5, 0.8, 1, 1.25, 1.5, 1.75, 1.9, 2.15, 2.35, 2.5, 2.75, 3, 3.2]
CH12_ADCI = [0, 0.01, 0.1, 1, 2, 3, 3.2]
CH3_DACV = [0.1, 0.2, 0.4, 0.85, 1.2, 1.8, 2.55, 3.1, 3.4, 4.1, 4.5, 5, 5.3]
CH3_ADCV = [0, 0.005, 0.01, 0.02, 0.05, 0.1, 0.5, 1, 3, 5, 5.3]
CH3_DACI = [0.1, 0.5, 1, 1.25, 1.5, 1.75, 2, 2.25, 2.5, 2.75, 3, 3.2]
CH3_ADCI = [0, 0.1, 1, 2, 3, 3.2]

MODES = {
    "voltage": dict(
        dmm_init=("*CLS", "SYST:REM", 'FUNC "VOLT:DC"'),
        ident="V", unit="V", clear="ALL",
        dac12=CH12_DACV, adc12=CH12_ADCV, dac3=CH3_DACV, adc3=CH3_ADCV,
        spot_set=":SOUR{ch}:VOLT {v:g}", spot_meas=":MEAS:VOLT? CH{ch}",
        spot12=(1, 5, 10, 20, 30), spot3=(0.1, 1, 3, 5),
    ),
    "current": dict(
        dmm_init=("*CLS", "SYST:REM", 'FUNC "CURR:DC"', "CURR:DC:RANG 10"),
        ident="C", unit="A", clear=None,  # do NOT clear -- preserve the V cal
        dac12=CH12_DACI, adc12=CH12_ADCI, dac3=CH3_DACI, adc3=CH3_ADCI,
        spot_set=":SOUR{ch}:CURR {v:g}", spot_meas=":MEAS:CURR? CH{ch}",
        spot12=(0.1, 0.5, 1, 2, 3), spot3=(0.1, 0.5, 1, 2, 3),
    ),
}


class PersistentScpi:
    """One held TCP connection to an instrument's raw SCPI socket."""

    def __init__(self, host, port, timeout=12.0, init_cmds=(), retry_wait=4.0, retries=3):
        """Open and hold one socket to host:port, sending init_cmds once per connect.

        init_cmds run on every (re)open -- e.g. the DMM's ("*CLS", "SYST:REM",
        FUNC ...) so a reconnect restores remote mode and the measurement function.
        """
        self.host, self.port, self.timeout = host, port, timeout
        self.init_cmds, self.retry_wait, self.retries = init_cmds, retry_wait, retries
        self._sock = None
        self._open()

    def _open(self):
        """Connect with retry/backoff, then send the per-connection init commands."""
        last = None
        for attempt in range(self.retries):
            if attempt:
                time.sleep(self.retry_wait)
            try:
                self._sock = socket.create_connection((self.host, self.port), self.timeout)
                for cmd in self.init_cmds:
                    self._sock.sendall((cmd + "\n").encode("ascii"))
                    time.sleep(0.15)
                return
            except OSError as exc:
                last = exc
        raise SystemExit(f"cannot open {self.host}:{self.port}: {last}")

    def write(self, command):
        """Send one SCPI command; no reply is read."""
        self._sock.sendall((command + "\n").encode("ascii"))

    def query(self, command, timeout=None):
        """Send one SCPI query and return its single-line reply (blocks until newline/timeout)."""
        t = timeout or self.timeout
        self._sock.sendall((command + "\n").encode("ascii"))
        buf = bytearray()
        deadline = time.monotonic() + t
        while b"\n" not in buf:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise TimeoutError(f"no reply to {command!r}")
            self._sock.settimeout(remaining)
            chunk = self._sock.recv(4096)
            if not chunk:
                raise ConnectionError("connection closed")
            buf.extend(chunk)
        return bytes(buf).split(b"\n", 1)[0].rstrip(b"\r").decode("ascii", "replace")

    def close(self, final_cmds=()):
        """Send any final_cmds (e.g. SYST:LOC to release the meter), then close the socket."""
        if self._sock is None:
            return
        for cmd in final_cmds:
            try:
                self._sock.sendall((cmd + "\n").encode("ascii"))
                time.sleep(0.1)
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


def dmm_read(dmm, n=3):
    """Return the mean of n reference-meter readings.

    Triggers n READ? samples and averages them to cut noise. Parses the first
    comma-separated field because the 8846A can return a primary plus a
    secondary display value.
    """
    vals = [float(dmm.query("READ?", timeout=15).split(",")[0]) for _ in range(n)]
    return sum(vals) / len(vals)


def main():
    """Enter cal mode for one channel/mode, run the DAC then ADC tables against the
    reference meter, spot-check, and commit only with --commit (else leave in RAM)."""
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--dp832", required=True)
    ap.add_argument("--dmm", required=True)
    ap.add_argument("--dp832-port", type=int, default=5555)
    ap.add_argument("--dmm-port", type=int, default=3490)
    ap.add_argument("--channel", type=int, default=1, choices=(1, 2, 3))
    ap.add_argument("--mode", choices=("voltage", "current"), default="voltage")
    ap.add_argument("--passwords", default="11111,2012")
    ap.add_argument("--settle", type=float, default=2.0)
    ap.add_argument("--compliance", type=float, default=5.0,
                    help="CC-mode compliance voltage for current cal (default 5)")
    ap.add_argument("--commit", action="store_true")
    args = ap.parse_args()
    ch = args.channel
    cfg = MODES[args.mode]
    dac = cfg["dac3"] if ch == 3 else cfg["dac12"]
    adc = cfg["adc3"] if ch == 3 else cfg["adc12"]
    spot = cfg["spot3"] if ch == 3 else cfg["spot12"]

    psu = PersistentScpi(args.dp832, args.dp832_port)
    dmm = PersistentScpi(args.dmm, args.dmm_port, init_cmds=cfg["dmm_init"])

    print("DP832 :", psu.query("*IDN?"))
    print("DMM   :", dmm.query("*IDN?"))
    print(f"\nCalibrating CH{ch} {args.mode.upper()} "
          f"(DAC {len(dac)} pts, ADC {len(adc)} pts)  commit={args.commit}")
    if args.mode == "current":
        print("Current mode: DMM in series on 10 A / LO; channel runs in CC. "
              "The voltage cal is NOT cleared.\n")

    def check(label):
        """Read the DP832 error queue after a step; abort unless it reports 'no error'."""
        err = psu.query(":SYSTem:ERRor?")
        if not err.lstrip().startswith(("0", "+0")):
            abort(f"{label}: DP832 error {err}")

    def abort(msg):
        """Fail safe: turn the output off, warn nothing was committed, close, exit 1.

        No :CAL:End is sent, so a power-cycle restores the previously saved cal.
        """
        print(f"\n*** ABORT: {msg}", file=sys.stderr)
        try:
            psu.write(f":OUTPut CH{ch},OFF")
        except OSError:
            pass
        print("*** Nothing committed. POWER-CYCLE the DP832 to restore the saved "
              "calibration.", file=sys.stderr)
        dmm.close(("SYST:LOC",)); psu.close()
        sys.exit(1)

    # 1. password (before any destructive step)
    chosen = None
    for pw in [p.strip() for p in args.passwords.split(",") if p.strip()]:
        psu.write(f"CALibration:Start {pw},CH{ch}")
        err = psu.query(":SYSTem:ERRor?")
        if err.lstrip().startswith(("0", "+0")):
            chosen = pw
            print(f"cal mode entered (password {pw}).")
            break
        print(f"  password {pw} rejected: {err}")
    if chosen is None:
        print("No password accepted; nothing changed.", file=sys.stderr)
        dmm.close(("SYST:LOC",)); psu.close(); sys.exit(2)

    # 2. clear (only in voltage mode)
    if cfg["clear"]:
        print(f"Clearing CH{ch} cal ({cfg['clear']}) -- recoverable by power-cycle "
              "until commit...")
        psu.write(f"CALibration:Clear CH{ch},{cfg['clear']}"); check("clear")

    # 3. enable output (current mode needs compliance voltage; it drops in CC)
    if args.mode == "current":
        psu.write(f":SOUR{ch}:VOLT {args.compliance}"); check("set compliance V")
    psu.write(f":OUTPut CH{ch},ON"); check("output on")
    time.sleep(1.0)

    # 4. calibrate DAC (index 1) then ADC (index 0)
    def run_table(what, table, index):
        """Calibrate one table (output DAC or readback ADC).

        For each setpoint: command the DP832 to it (CAL:Set), let it settle, read
        the reference meter, and feed that true value back (CAL:MEAS).
        index 1 = output DAC, index 0 = readback ADC.
        """
        print(f"\n=== {what} ({len(table)} points) ===")
        print(f"{'pt':>3} {'command':>10} {'8846A':>13} {'was off by':>12}")
        for step, v in enumerate(table):
            psu.write(f"CALibration:Set CH{ch},{cfg['ident']},{step},{v:g}{cfg['unit']},{index}")
            check(f"{what} set pt{step}")
            time.sleep(args.settle)
            ref = dmm_read(dmm)
            psu.write(f"CALibration:MEAS CH{ch},{cfg['ident']},{step},{ref:g}{cfg['unit']},{index}")
            check(f"{what} meas pt{step}")
            print(f"{step:>3} {v:>10.4f} {ref:>13.6f} {ref - v:>+12.4f}")

    run_table(f"DAC-{cfg['ident']} (output)", dac, 1)
    run_table(f"ADC-{cfg['ident']} (readback)", adc, 0)

    # 5. post-cal spot check
    print(f"\n=== post-cal spot check (command vs DP832 readback vs 8846A) ===")
    try:
        print(f"{'set':>7} {'DP832 rb':>11} {'8846A':>13}")
        for v in spot:
            psu.write(cfg["spot_set"].format(ch=ch, v=v)); time.sleep(args.settle)
            rb = psu.query(cfg["spot_meas"].format(ch=ch))
            ref = dmm_read(dmm)
            print(f"{v:>7} {rb:>11} {ref:>13.6f}")
    except Exception as exc:  # noqa: BLE001
        print(f"(spot check unavailable in cal mode: {exc})")

    psu.write(f":OUTPut CH{ch},OFF")

    # 6. commit or not
    if args.commit:
        psu.write(f"CALibration:End {date.today().isoformat()},CH{ch}")
        err = psu.query(":SYSTem:ERRor?")
        ok = err.lstrip().startswith(("0", "+0"))
        print(f"\n*** CH{ch} {args.mode} cal {'COMMITTED' if ok else 'commit ERROR: '+err}.")
    else:
        print("\n*** NOT committed (active in RAM only). Eyeball the spot check, then:")
        print("***   keep it: re-run with --commit, or discard it: POWER-CYCLE the DP832.")

    dmm.close(("SYST:LOC",)); psu.close()
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        print("\ninterrupted -- power-cycle the DP832 to restore the saved cal.",
              file=sys.stderr)
        sys.exit(130)
