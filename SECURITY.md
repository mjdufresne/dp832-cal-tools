# Security Policy

## Reporting a vulnerability

Please report security issues **privately** using GitHub's
[Report a vulnerability](https://github.com/mjdufresne/dp832-cal-tools/security/advisories/new)
button (the repository's *Security* tab). Do not open a public issue for a
vulnerability. You can expect an initial response within a few days.

## Scope

These tools send SCPI commands to lab instruments over the network and can
change a power supply's calibration and enable its outputs. Reports about unsafe
instrument control — for example a path that could commit a bad calibration or
enable an output unexpectedly — are in scope and welcome. The tools have no
runtime dependencies (Python standard library only), so most risk is in the
control logic itself.

## Supported versions

This is a small tool maintained on a best-effort basis; fixes land on `main`.
