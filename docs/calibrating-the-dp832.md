# Calibrating a Rigol DP832/DP832A over LAN SCPI

How to verify and (re)calibrate a Rigol DP832/DP832A against a reference DMM
using the scripts in this repository. Replace `<dp832-ip>` and `<dmm-ip>` with
your instruments' addresses.

> These scripts can change the supply's calibration and enable its outputs.
> Work through the verify step first, and keep the default no-commit behaviour
> until you trust the results.

## Prerequisites

- A **DP832 in DP832A mode with a LAN interface** and reasonably recent
  firmware. (The base DP832 can be model-unlocked to DP832A and updated; that
  procedure is documented on the EEVblog "Rigol DP832 - Firmware list and bugs"
  thread and is out of scope here.)
- The DP832 reachable on its **raw SCPI socket, TCP 5555**.
- A **reference DMM better than the supply you are calibrating.** These scripts
  target a **Fluke 8846A**, and its own calibration must be current for the
  result to mean anything.

## Reference DMM (Fluke 8846A) setup

- **Make LAN the active remote interface:** front panel `PORT IF -> SELECT PORT
  -> LAN`. Only one of RS-232C / IEEE-488 / LAN is active at once, so a network
  IP alone is not enough.
- The SCPI socket is **TCP 3490** and needs no login (port 23 is a separate
  telnet admin shell).
- It allows **one connection at a time** and resets rapid reconnects, so the
  scripts hold a single session and close it cleanly. If it wedges, re-select
  LAN or power-cycle the meter.
- `SYST:REM` is required before any triggered read, and `READ?` can return two
  comma-separated values (the scripts parse the first). For DC volts the leads
  go on **Input HI / LO**, not the Sense terminals.

The scripts encode all of this; a different SCPI DMM can be used with small
edits to the DMM class.

## 1. Verify (read-only)

Always start here — it changes nothing and tells you whether a calibration is
even needed.

```bash
# Identify both instruments, change nothing:
python3 dp832a_verify.py --dp832 <dp832-ip> --dmm <dmm-ip> --idn-only

# Sweep CH1 and print DP832-vs-DMM error at each setpoint:
python3 dp832a_verify.py --dp832 <dp832-ip> --dmm <dmm-ip> \
    --channel 1 --volts 1,5,10,20,30
```

For a voltage check the DMM leads sit directly across the channel output
(high-impedance). If the errors are within your tolerance, you are done.

## 2. Calibrate

`dp832_calibrate.py` uses the DP832 `:CALibration` SCPI interface, one channel
at a time, voltage then current.

Key safety behaviour:

- **Voltage mode clears the whole channel's cal** at the start, so **do voltage
  first, then current** (current mode does not clear — it would wipe the voltage
  cal).
- **Nothing is persisted until commit.** By default the script runs but does
  **not** commit: the new cal is active in RAM so you can eyeball the spot
  check, and a **power-cycle reverts it**. Re-run with `--commit` to write it
  permanently.
- After a commit the previous cal for that channel/table is gone. **Verify
  before committing.**

### Voltage (leads across the output)

```bash
# Dry run (no commit) — review the spot check:
python3 dp832_calibrate.py --dp832 <dp832-ip> --dmm <dmm-ip> --channel 1

# Happy with it? Commit:
python3 dp832_calibrate.py --dp832 <dp832-ip> --dmm <dmm-ip> --channel 1 --commit
```

### Current (DMM in series)

Wire the **DMM in DC-current mode on its 10 A input, in series** with the
channel output — the channel drives current through the meter and runs in
constant-current. Nothing else on those terminals.

```bash
python3 dp832_calibrate.py --dp832 <dp832-ip> --dmm <dmm-ip> \
    --channel 1 --mode current             # dry run
python3 dp832_calibrate.py --dp832 <dp832-ip> --dmm <dmm-ip> \
    --channel 1 --mode current --commit     # persist
```

Repeat voltage + current for each channel you use.

## 3. Re-verify

After committing, run `dp832a_verify.py` again to confirm the output now tracks
the reference across the range.

## Notes

- If a run looks wrong, **power-cycle the DP832 before committing** to restore
  the saved calibration.
- The 8846A can crash/blue-screen on its own occasionally (a known meter bug);
  the symptom over SCPI is `READ?` hanging. Power-cycle and re-run.
- `stability_log.py` records a channel's drift versus the reference over hours,
  useful for checking warm-up and settling after calibration.
