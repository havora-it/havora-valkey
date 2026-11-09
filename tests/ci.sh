#!/bin/sh
# Lint, Tests, Paketbau und Installationstest in Debian (als root, verändert
# das System: nur in einem Wegwerf-Container). Aufruf aus
# tests/run-in-container.sh (podman) oder direkt im CI-Container.
# $1: Quellverzeichnis (Standard: dieses Repo)
set -eu
src=$(cd "${1:-$(dirname "$0")/..}" && pwd)
apt-get update -qq
DEBIAN_FRONTEND=noninteractive apt-get install -qq -y --no-install-recommends \
	build-essential shellcheck pyflakes3 gitleaks python3-pytest python3-jinja2 python3-jsonschema \
	python3-yaml debhelper devscripts lintian fakeroot systemd >/dev/null
cp -a "$src" /build && cd /build
sh tests/lint.sh
python3 -m pytest -q -p no:cacheprovider tests
dpkg-buildpackage -us -uc -b >/dev/null
lintian --fail-on error,warning ../havora-valkey_*.deb
# Platzhalter für havora-core und havora-host (eigene Repos) und podman
# (der Installationstest startet keinen Container). Version ist die
# Mindestversion aus debian/control
for p in havora-core havora-host podman; do
	v=$(sed -n "s/.*$p (>= \([^)]*\)).*/\1/p" debian/control | head -n1)
	mkdir -p /tmp/$p/DEBIAN
	printf "Package: %s\nVersion: %s\nArchitecture: all\nMaintainer: Test <test@example.org>\nDescription: Platzhalter\n" $p "${v:-0.0.0}" > /tmp/$p/DEBIAN/control
	dpkg-deb -b /tmp/$p /tmp/$p.deb >/dev/null
done
DEBIAN_FRONTEND=noninteractive apt-get install -qq -y /tmp/havora-core.deb /tmp/havora-host.deb /tmp/podman.deb >/dev/null
DEBIAN_FRONTEND=noninteractive apt-get install -qq -y ../havora-valkey_*.deb >/dev/null
for f in module.yaml schema.json bin/status quadlet/havora-valkey.container \
	templates/valkey-users.acl.j2 templates/valkey.env.j2; do
	test -f "/usr/share/havora/modules/valkey/$f"
done
test -x /usr/share/havora/modules/valkey/bin/status
# Socket-Verzeichnis (ADR 0037): tmpfiles, Gruppe, Unit nicht aktiviert
test -f /usr/lib/tmpfiles.d/havora-valkey.conf
getent group hv-valkey-clients >/dev/null
test "$(systemctl is-enabled havora-valkey-rundir.service 2>/dev/null || true)" = disabled
systemd-analyze verify /usr/lib/systemd/system/havora-valkey-rundir.service
# Neuinstallation behält die Gruppe
DEBIAN_FRONTEND=noninteractive apt-get install -qq -y --reinstall ../havora-valkey_*.deb >/dev/null
getent group hv-valkey-clients >/dev/null
echo "Installationstest OK"
