## What this changes


## Checklist

- [ ] `python3 -m py_compile dp832_calibrate.py dp832a_verify.py stability_log.py` passes
- [ ] `pipx run reuse lint` passes (new files have license info)
- [ ] No instrument serial numbers, IP addresses, or credentials in the diff
- [ ] Still dependency-free (Python standard library only)
- [ ] For calibration-logic changes: tested against real hardware with a trusted reference
