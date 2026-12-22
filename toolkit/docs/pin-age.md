# How old is the Botværk pin?

Doctor's status-check step (`reusable-toolkit-doctor.yml`, or `doctor --repo OWNER/NAME` locally) adds a `doctor.pin-age` row for every full Botværk SHA in `.github/workflows/`: how many commits it is behind Botværk `main`, and the newest SHA. It reads the public Botværk repository with the job's own token.

The row is `PASS` or `WARN`, never `FAIL`, so it cannot block a pull request. A finding that starts with `ERROR:` means the age is unknown, not that the pin is current.

To keep a pin back on purpose, name the exact SHA and why in `.botvaerk/config.json` (merged into the existing JSON; read from the base commit, so it counts after it is merged):

```json
{"params": {"doctor.pin-age": {"keep": {"<40-character SHA>": "why it is kept back"}}}}
```

The declaration covers that SHA only: after the next re-pin the new pin is compared again.

A repository that does not run doctor gets no row.
