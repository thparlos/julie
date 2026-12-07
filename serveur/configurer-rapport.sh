#!/usr/bin/env bash
# CallPlot : analyses demandées par e-mail. Règle la boîte relevée (ex. rapport@callplot.io) dans /etc/julie/julie.env,
# vérifie la connexion IMAP, puis redémarre le site. Les autres réglages ne sont pas touchés.
# À lancer en root :  bash serveur/configurer-rapport.sh
set -euo pipefail
F=/etc/julie/julie.env
[ -f "$F" ] || { echo "$F introuvable : lancez d'abord configurer.sh"; exit 1; }
read -rp "Adresse qui reçoit les demandes [rapport@callplot.io] : " ADRESSE; ADRESSE=${ADRESSE:-rapport@callplot.io}
read -rp "Serveur IMAP de cette boîte [ssl0.ovh.net] : " HOTE; HOTE=${HOTE:-ssl0.ovh.net}
read -rp "Identifiant IMAP [$ADRESSE] : " UTIL; UTIL=${UTIL:-$ADRESSE}
read -rsp "Mot de passe de la boîte (non affiché) : " MDP; echo
JULIE_HOTE="$HOTE" JULIE_UTIL="$UTIL" JULIE_MDP="$MDP" python3 - <<'PY'
import imaplib, os, ssl, sys
try:
    b = imaplib.IMAP4_SSL(os.environ["JULIE_HOTE"], 993, ssl_context=ssl.create_default_context(), timeout=20)
    b.login(os.environ["JULIE_UTIL"], os.environ["JULIE_MDP"]); b.select("INBOX"); b.logout()
    print("Connexion à la boîte réussie.")
except Exception as e:
    sys.exit(f"Connexion impossible : {e}\nRien n'a été modifié.")
PY
cp -p "$F" "$F.sauvegarde-$(date +%Y%m%d-%H%M%S)"
JULIE_F="$F" ADRESSE="$ADRESSE" HOTE="$HOTE" UTIL="$UTIL" MDP="$MDP" python3 - <<'PY'
import os
f = os.environ["JULIE_F"]
q = lambda v: '"' + v.replace("\\", "\\\\").replace('"', '\\"') + '"'
nouveaux = {"JULIE_RAPPORT_ADRESSE": q(os.environ["ADRESSE"].strip().lower()), "JULIE_RAPPORT_IMAP_HOTE": os.environ["HOTE"],
            "JULIE_RAPPORT_IMAP_UTILISATEUR": q(os.environ["UTIL"]), "JULIE_RAPPORT_IMAP_MOT_DE_PASSE": q(os.environ["MDP"])}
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
systemctl restart julie 2>/dev/null && echo "Site redémarré : la boîte $ADRESSE est relevée toutes les minutes (journalctl -u julie)." \
  || echo "Redémarrez : systemctl restart julie"
