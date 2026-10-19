# The mock rehearsal

## Sub-features

- `seed-sandbox.sh` against the mock service: the labels and issues are made, and a second run changes nothing (`0 created`).
- The mock service put back at its seeds.

## How to get to it (user POV)

The owner points `GITHUB_API_URL` at `http://localhost:8000/github` and runs `seed-sandbox.sh` twice by hand.
Here:

```bash
$S/run.sh sandbox script -- --rehearse
```

## Driving it with the harness

`prepare.sh --rehearse` launches the isolated mock stack and runs the shared doctor.
`verify.sh --rehearse` sets `GITHUB_API_URL` to the copy's mock service, `AIATM_GITHUB_REPO=mock/sandbox` and a stand-in token, so nothing in it can reach GitHub, then runs the seed script twice and resets the mock.
Each step prints a `== <script>` header, and the last line is `verify: the seed script ran against the mock service, and is idempotent`.

## Gotchas

- `verify-sandbox.sh` and `reset-sandbox.sh` are not in it: the mock service serves no issue timeline and no branch listing, so the live pass is the only place they run.
- It proves the seed script's wiring and idempotence, not the real GitHub permissions: the doctor in live mode covers those.
- It changes the mock service's data, and resets it at the end.
- It says nothing about a real model or a real repo, so it never replaces a live pass.
