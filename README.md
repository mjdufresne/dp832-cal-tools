# dp832-cal-tools

[![checks](https://github.com/mjdufresne/dp832-cal-tools/actions/workflows/checks.yml/badge.svg)](https://github.com/mjdufresne/dp832-cal-tools/actions/workflows/checks.yml)
[![REUSE status](https://api.reuse.software/badge/github.com/mjdufresne/dp832-cal-tools)](https://api.reuse.software/info/github.com/mjdufresne/dp832-cal-tools)

Stdlib-only Python tools to **verify and calibrate** a Rigol DP832 / DP832A
bench power supply against a reference DMM over LAN SCPI.

Three small, dependency-free scripts:

| Script | What it does | Writes to the supply? |
|---|---|---|
| `dp832a_verify.py` | Read-only DC-voltage accuracy check vs a reference DMM | No — measures only |
| `dp832_calibrate.py` | Voltage + current calibration (output DAC + readback ADC) | **Yes — destructive** |
| `stability_log.py` | Long-run drift log (CSV) of a channel vs the reference DMM | No — measures only |

> **Warning:** `dp832_calibrate.py` writes calibration constants. Read its
> header and the [calibration guide](docs/calibrating-the-dp832.md) before
> running it. By default it does **not** commit — a power-cycle reverts an
> uncommitted run.

## Requirements

- **Python 3 — standard library only. Nothing to `pip install`.**
  (Developed on Python 3.12.)
- **LAN access** to the instruments on their SCPI ports:
  - Rigol DP832A (or a DP832 with LAN) — raw SCPI socket, TCP **5555**.
    **LAN only;** a base DP832 with just USB-B is not yet supported (would need a
    USB-TMC backend).
  - Reference DMM — a **Fluke 8846A** on raw SCPI socket TCP **3490** by
    default, with LAN set as its active remote interface.
- The instruments configured for LAN SCPI (see the guide).

## Platform

Developed and tested on **Linux Mint** (Python 3.12). The code is plain
cross-platform Python (standard-library TCP sockets), so it should run anywhere
Python 3 runs — but **other Linux distributions, Windows, and macOS are
untested and may need further attention** (for example `python3` vs `python`,
firewall rules for the SCPI ports, or shell quoting in the example commands).

## Quick start

```bash
# Prove connectivity, change nothing:
python3 dp832a_verify.py --dp832 <dp832-ip> --dmm <dmm-ip> --idn-only

# Verify CH1 accuracy at a few setpoints:
python3 dp832a_verify.py --dp832 <dp832-ip> --dmm <dmm-ip> \
    --channel 1 --volts 1,5,10,20,30

# Calibrate CH1 voltage (NOT committed by default — review, then add --commit):
python3 dp832_calibrate.py --dp832 <dp832-ip> --dmm <dmm-ip> --channel 1
```

Every script has `--help` and a detailed header docstring. The full workflow is
in [docs/calibrating-the-dp832.md](docs/calibrating-the-dp832.md).

## Reference DMM

These scripts use a **Fluke 8846A** as the reference and encode its quirks
(a single held socket, `SYST:REM` before triggered reads, `READ?` returning
primary + secondary values). A different SCPI DMM can be substituted with small
edits to the `DmmSocket` / `Dmm` class in each script.

## Contributing

Issues and pull requests are welcome — this repo is where these tools are
developed. See [CONTRIBUTING.md](CONTRIBUTING.md).

## License and credits

- **Code:** MIT (`LICENSES/MIT.txt`).
- **Documentation:** CC-BY-SA-4.0 (`LICENSES/CC-BY-SA-4.0.txt`).
- Per-file licensing follows the [REUSE](https://reuse.software/) specification
  (`REUSE.toml`); `reuse lint` passes clean.

`dp832_calibrate.py` derives its calibration-point tables and the DP832
`:CALibration` SCPI sequence from
[dp832cal](https://github.com/stupid-beard/dp832cal) by stupid-beard, used with
attribution as functional calibration data.

## Safety

This tooling can change a power supply's calibration and enable its outputs.
You are responsible for correct wiring, current limits, and for verifying
results against a trusted reference before relying on them. No warranty — see
the license.
