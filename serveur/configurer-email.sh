#!/usr/bin/env bash
# Julie AI : règle le nom de domaine du site et le service d'envoi des e-mails dans /etc/julie/julie.env.
# Les autres réglages (base, clés) ne sont pas touchés. À lancer en root :  bash serveur/configurer-email.sh
# Puis : bash serveur/deployer.sh  (met à jour HTTPS et redémarre Julie)
set -euo pipefail
F=/etc/julie/julie.env
[ -f "$F" ] || { echo "$F introuvable : lancez d'abord configurer.sh"; exit 1; }
val() { grep -m1 "^$1=" "$F" | cut -d= -f2- | sed 's/^"//; s/"$//' || true; }
ANCIEN="$(val JULIE_DOMAINE)"
read -rp "Nom de domaine du site [callplot.io] : " DOMAINE; DOMAINE=${DOMAINE:-callplot.io}
read -rp "Adresse d'envoi [noreply@$DOMAINE] : " ADRESSE; ADRESSE=${ADRESSE:-noreply@$DOMAINE}
echo "Service d'envoi :"
echo "  1) Scaleway Transactional Email"
echo "  2) Brevo"
echo "  3) Boîte e-mail OVH"
read -rp "Votre choix [1] : " CHOIX; CHOIX=${CHOIX:-1}
case "$CHOIX" in
  1) HOTE=smtp.tem.scaleway.com; PORT=465
     read -rp "Project ID Scaleway (Transactional Email > votre domaine) : " UTIL
     read -rsp "Clé secrète de l'API (Secret Key) : " MDP; echo ;;
  2) HOTE=smtp-relay.brevo.com; PORT=587
     read -rp "Identifiant SMTP Brevo (ex. 8a1b2c001@smtp-brevo.com) : " UTIL
     read -rsp "Clé SMTP Brevo : " MDP; echo ;;
  3) HOTE=ssl0.ovh.net; PORT=465; UTIL="$ADRESSE"
     read -rsp "Mot de passe de $ADRESSE : " MDP; echo ;;
  *) echo "Choix inconnu."; exit 1 ;;
esac
cp -p "$F" "$F.sauvegarde-$(date +%Y%m%d-%H%M%S)"
JULIE_F="$F" ANCIEN="$ANCIEN" DOMAINE="$DOMAINE" ADRESSE="$ADRESSE" MDP="$MDP" HOTE="$HOTE" PORT="$PORT" UTIL="$UTIL" python3 - <<'PY'
import os
f = os.environ["JULIE_F"]
d, ancien = os.environ["DOMAINE"], os.environ["ANCIEN"]
q = lambda v: '"' + v.replace("\\", "\\\\").replace('"', '\\"') + '"'
nouveaux = {
    "JULIE_URL": f"https://{d}",
    "JULIE_DOMAINE": d,
    "JULIE_SMTP_HOTE": os.environ["HOTE"],
    "JULIE_SMTP_PORT": os.environ["PORT"],
    "JULIE_SMTP_UTILISATEUR": os.environ["UTIL"],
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
echo "Étape suivante : bash serveur/deployer.sh (ou systemctl restart julie si le code est déjà à jour)"
