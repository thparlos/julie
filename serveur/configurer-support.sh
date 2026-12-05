#!/usr/bin/env bash
# CallPlot : règle le support dans /etc/julie/julie.env, puis redémarre le site.
#  - JULIE_ADMINS : e-mails des administrateurs CallPlot (page /admin/support : répondre et changer le statut)
#  - JULIE_EMAIL_SUPPORT : adresse qui reçoit les nouvelles demandes et les demandes « Être prévenu »
# Les autres réglages ne sont pas touchés. À lancer en root :  bash serveur/configurer-support.sh
set -euo pipefail
F=/etc/julie/julie.env
[ -f "$F" ] || { echo "$F introuvable : lancez d'abord configurer.sh"; exit 1; }
read -rp "E-mail(s) des administrateurs CallPlot (séparés par des virgules) : " ADMINS
read -rp "Adresse qui reçoit les demandes de support [support@callplot.io] : " SUPPORT; SUPPORT=${SUPPORT:-support@callplot.io}
cp -p "$F" "$F.sauvegarde-$(date +%Y%m%d-%H%M%S)"
JULIE_F="$F" ADMINS="$ADMINS" SUPPORT="$SUPPORT" python3 - <<'PY'
import os
f = os.environ["JULIE_F"]
q = lambda v: '"' + v.replace("\\", "\\\\").replace('"', '\\"') + '"'
nouveaux = {"JULIE_ADMINS": q(os.environ["ADMINS"].strip()), "JULIE_EMAIL_SUPPORT": q(os.environ["SUPPORT"].strip())}
lignes, vus = [], set()
for l in open(f, encoding="utf-8").read().splitlines():
    cle = l.split("=", 1)[0]
    if cle in nouveaux:
        l = f"{cle}={nouveaux[cle]}"; vus.add(cle)
    lignes.append(l)
lignes += [f"{k}={v}" for k, v in nouveaux.items() if k not in vus]
open(f, "w", encoding="utf-8").write("\n".join(lignes) + "\n")
PY
chown root:julie "$F"; chmod 640 "$F"
systemctl restart julie 2>/dev/null && echo "Site redémarré. Page d'administration : https://callplot.io/admin/support" || echo "Redémarrez : systemctl restart julie"
