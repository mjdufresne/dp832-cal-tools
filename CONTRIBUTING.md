# Contributing

Thanks for your interest! This repository is the source of truth for these
tools — issues and pull requests are welcome here.

## Development

- **No dependencies.** The tools are Python 3 standard library only; you just
  need Python 3 (developed on 3.12). Please keep it dependency-free — no
  third-party runtime imports.
- Each script has a detailed header docstring; match that style for new code.

## Before you open a PR

- `python3 -m py_compile dp832_calibrate.py dp832a_verify.py stability_log.py`
- `pipx run reuse lint` — the repo is [REUSE](https://reuse.software/)-compliant,
  so new files need copyright + license info (usually added to `REUSE.toml`).

CI runs both of these on every pull request.

## A note on safety

`dp832_calibrate.py` writes calibration constants to a power supply and enables
its outputs. If you change calibration logic, test against real hardware with a
trusted reference before proposing it — a bad calibration is worse than none.

## License

By contributing, you agree your contributions are licensed under this project's
terms: MIT for code, CC-BY-SA-4.0 for documentation.
