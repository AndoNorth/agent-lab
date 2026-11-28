# Vendored acli

The Atlassian CLI binaries the `jira-tracker` image uses, version 1.3.41-stable (linux amd64 and arm64).
They are committed because Atlassian publishes only a `latest` download URL: a pin on that URL breaks the build at every release, and this repository is private so release assets cannot be fetched without credentials.
`SHA256SUMS` is checked inside the image build, so a changed binary fails the build.

To move to a newer release:

1. `curl -sSfL -o acli-linux-amd64 https://acli.atlassian.com/linux/latest/acli_linux_amd64/acli`, and the same for `arm64`.
2. Run the amd64 file with `--version`, and read the release notes.
3. Regenerate `SHA256SUMS` with `sha256sum acli-linux-amd64 acli-linux-arm64 > SHA256SUMS`.
4. Update the version in this file and in `docs/guides/dev-env-setup.md`, then rebuild the jira image and run `scripts/check-jira-tracker.sh`.
