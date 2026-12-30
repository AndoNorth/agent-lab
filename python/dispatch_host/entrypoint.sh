#!/bin/sh
# Starts the mock stack's dispatch host: a throwaway git copy of the workspace template, a clone of the repo's HEAD (from
# the bundle stack.sh writes), then sshd in the foreground. Everything lives in this container's own filesystem, so removing
# the container removes the copies. hc_dispatch commits snapshots into the workspace copy only; the clone is read by the build.
set -eu
KEYS=/run/dispatch/authorized_keys
[ -s "$KEYS" ] || { echo "dispatch-host: no authorized key mounted at $KEYS" >&2; exit 1; }
[ -d /workspace-template/.claude ] || { echo "dispatch-host: workspace-template is not mounted at /workspace-template" >&2; exit 1; }
BUNDLE=/run/dispatch/source.bundle
[ -s "$BUNDLE" ] || { echo "dispatch-host: no bundle of the repo mounted at $BUNDLE" >&2; exit 1; }

ssh-keygen -A >/dev/null
mkdir -p /run/sshd /home/lab/.ssh "$XDG_RUNTIME_DIR"
install -m 600 "$KEYS" /home/lab/.ssh/authorized_keys
# A container that is started again (after a Docker restart) runs this again over its old filesystem: the earlier copies,
# its sandboxes, staged run files, stale hc sockets and the ready marker go first, so a copy is never nested inside itself and "ready" is never stale.
rm -rf "${SFCT_DISPATCH_WORKSPACE:?}" "${SFCT_DISPATCH_SOURCE:?}" /home/lab/.lab /run/dispatch/ready "${XDG_RUNTIME_DIR:?}"/* "${XDG_RUNTIME_DIR:?}"/.[!.]*
cp -a /workspace-template "$SFCT_DISPATCH_WORKSPACE"
chown -R lab:lab /home/lab "$XDG_RUNTIME_DIR"
chmod 700 "$XDG_RUNTIME_DIR"
runuser -u lab -- sh -c '
  cd "$1" && git init -q -b main && git add -A \
    && git -c user.name=lab -c user.email=lab@localhost commit -q -m "workspace template copy"
' sh "$SFCT_DISPATCH_WORKSPACE"
# The checkout of the repo's HEAD that a run builds the workspace from (SFCT_HC_WORKSPACE_SOURCE). It is a clone, so it
# has its own .git, unlike the template copy above, and the build reads only the commits in it.
runuser -u lab -- git clone -q "$BUNDLE" "$SFCT_DISPATCH_SOURCE"
# Read by the doctor: the commit the throwaway copy started from.
runuser -u lab -- git -C "$SFCT_DISPATCH_WORKSPACE" rev-parse --short HEAD >/run/dispatch/ready

exec /usr/sbin/sshd -D -e -f /etc/ssh/sshd_config_dispatch
