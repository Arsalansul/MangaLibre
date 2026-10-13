#!/usr/bin/env bash
set -euo pipefail

[[ $(id -u) = 0 ]] || { echo 'run as root' >&2; exit 77; }
[[ -f ./mangalibre-ops && -f ./mangalibre-ops.conf ]] || {
  echo 'mangalibre-ops and filled mangalibre-ops.conf must be in the current directory' >&2
  exit 66
}
install -o root -g root -m 0755 ./mangalibre-ops /usr/local/sbin/mangalibre-ops
install -o root -g root -m 0600 ./mangalibre-ops.conf /etc/mangalibre-ops.conf
printf '%s\n' 'codexagent ALL=(root) NOPASSWD: /usr/local/sbin/mangalibre-ops *' >/etc/sudoers.d/mangalibre-ops
chmod 0440 /etc/sudoers.d/mangalibre-ops
visudo -cf /etc/sudoers.d/mangalibre-ops
sudo -u codexagent sudo -n /usr/local/sbin/mangalibre-ops status
