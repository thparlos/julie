#!/usr/bin/env bash
# Julie AI : règle le nom de domaine du site et l'envoi des e-mails (boîte OVH) dans /etc/julie/julie.env.
# Les autres réglages (base, clés) ne sont pas touchés. À lancer en root :  bash serveur/configurer-email.sh
# Puis : bash serveur/deployer.sh  (met à jour HTTPS et redémarre Julie)
set -euo pipefail
F=/etc/julie/julie.env
[ -f "$F" ] || { echo "$F introuvable : lancez d'abord configurer.sh"; exit 1; }
val() { grep -m1 "^$1=" "$F" | cut -d= -f2- | sed 's/^"//; s/"$//' || true; }
ANCIEN="$(val JULIE_DOMAINE)"
read -rp "Nom de domaine du site [callplot.io] : " DOMAINE; DOMAINE=${DOMAINE:-callplot.io}
read -rp "Adresse d'envoi (boîte créée chez OVH) [noreply@$DOMAINE] : " ADRESSE; ADRESSE=${ADRESSE:-noreply@$DOMAINE}
read -rsp "Mot de passe de $ADRESSE : " MDP; echo
cp -p "$F" "$F.sauvegarde-$(date +%Y%m%d-%H%M%S)"
JULIE_F="$F" ANCIEN="$ANCIEN" DOMAINE="$DOMAINE" ADRESSE="$ADRESSE" MDP="$MDP" python3 - <<'PY'
import os
f = os.environ["JULIE_F"]
d, ancien = os.environ["DOMAINE"], os.environ["ANCIEN"]
q = lambda v: '"' + v.replace("\\", "\\\\").replace('"', '\\"') + '"'
nouveaux = {
    "JULIE_URL": f"https://{d}",
    "JULIE_DOMAINE": d,
    "JULIE_SMTP_HOTE": "ssl0.ovh.net",
    "JULIE_SMTP_PORT": "465",
    "JULIE_SMTP_UTILISATEUR": os.environ["ADRESSE"],
    "JULIE_SMTP_MOT_DE_PASSE": q(os.environ["MDP"]),
    "JULIE_EXPEDITEUR": q(f"Julie <{os.environ['ADRESSE']}>"),
}
if ancien and ancien != d:
    nouveaux["JULIE_ANCIEN_DOMAINE"] = ancien   # les anciens liens redirigent vers le nouveau domaine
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
echo "Réglages enregistrés dans $F (copie de l'ancien fichier à côté)."
echo "Étape suivante : bash serveur/deployer.sh"
