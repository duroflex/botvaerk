# How old is the Botværk pin?

Doctor's status-check step (`reusable-toolkit-doctor.yml`, or `doctor --repo OWNER/NAME` locally) adds a `doctor.pin-age` row for every full Botværk SHA in `.github/workflows/`: how many commits it is behind Botværk `main`, and the newest SHA. It reads the public Botværk repository with the job's own token.

A SHA is seen in `uses: duroflex/botvaerk/...@<sha>`, in `toolkit_ref:`, and as the `ref:` of a checkout whose `with:` block names `repository: duroflex/botvaerk`. Not seen: a SHA held in an `env:` value or another variable, in a `pip install git+https` line, or in a composite action outside `.github/workflows/`; short SHAs, tags and branches are not compared.

At most 20 pins are compared, the most used first, and no new comparison starts after 120 seconds. Pins left out are named in an `ERROR:` finding.

The row is `PASS` or `WARN`, never `FAIL`, so it cannot block a pull request. A finding that starts with `ERROR:` means the age is unknown, not that the pin is current.

To keep a pin back on purpose, name the exact SHA and why in `.botvaerk/config.json` (merged into the existing JSON; read from the base commit, so it counts after it is merged):

```json
{"params": {"doctor.pin-age": {"keep": {"<40-character SHA>": "why it is kept back"}}}}
```

The declaration covers that SHA only: after the next re-pin the new pin is compared again.

A repository that does not run doctor gets no row.
