#!/usr/bin/env bash
# Julie AI : envoie un e-mail d'essai avec les réglages SMTP de /etc/julie/julie.env.
# À lancer en root :  bash /opt/julie/tester-email.sh vous@exemple.fr
set -euo pipefail
[ $# -eq 1 ] || { echo "Usage : bash $0 vous@exemple.fr"; exit 1; }
systemd-run --quiet --wait --pipe --collect \
  -p EnvironmentFile=/etc/julie/julie.env -p User=julie -p Group=julie -p WorkingDirectory=/opt/julie/app \
  /opt/julie/venv/bin/python emails.py "$1"
