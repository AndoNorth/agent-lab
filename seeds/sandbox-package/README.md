# acme-app

A small Python service (webhook delivery, billing, login, checkout) that the ticket-to-MR agent works on.
Run the tests with `python -m pytest`.

The package source is the single source for the sandbox repo, the `mock` profile's bare git remote and the local bare repo.
It lives in the agent repo at `seeds/sandbox-package/`, and the seed issues in `seeds/tickets.json` are written against it.
