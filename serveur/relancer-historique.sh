#!/usr/bin/env bash
# Julie AI : relance l'analyse des conversations des derniers jours (demandes à suivre sur l'historique).
# À lancer en root :
#   bash /opt/julie/relancer-historique.sh "Ki Space"            essai à blanc (7 jours)
#   bash /opt/julie/relancer-historique.sh "Ki Space" 7 lancer   relance réellement, jour par jour
set -euo pipefail
[ $# -ge 1 ] || { echo "Usage : bash $0 \"Ki Space\" [jours] [lancer]"; exit 1; }
systemd-run --quiet --wait --pipe --collect \
  -p EnvironmentFile=/etc/julie/julie.env -p User=julie -p Group=julie -p WorkingDirectory=/opt/julie/app \
  /opt/julie/venv/bin/python relancer_historique.py "$@"
