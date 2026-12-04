#!/usr/bin/env bash
# Julie AI : enregistre la clé de l'API IA (Scaleway Generative APIs) dans /etc/julie/julie.env,
# vérifie qu'elle fonctionne, puis redémarre Julie. Les autres réglages ne sont pas touchés.
# À lancer en root :  bash serveur/configurer-ia.sh
set -euo pipefail
F=/etc/julie/julie.env
[ -f "$F" ] || { echo "$F introuvable : lancez d'abord configurer.sh"; exit 1; }
echo "Clé secrète Scaleway (console Scaleway > IAM > Clés API > Secret Key)."
echo "Elle ne s'affiche pas pendant la saisie."
read -rsp "Secret Key : " CLE; echo
[ -n "$CLE" ] || { echo "Clé vide, rien n'est changé."; exit 1; }
read -rp "Plafond de minutes d'audio analysées par jour, tous hôtels [600] : " MAX; MAX=${MAX:-600}
[[ "$MAX" =~ ^[0-9]+$ ]] || { echo "Le plafond doit être un nombre."; exit 1; }
echo "== Vérification de la clé auprès de Scaleway"
# La clé passe par l'entrée standard de curl, pas par la ligne de commande (visible dans ps)
CODE=$(printf 'header = "Authorization: Bearer %s"\n' "$CLE" | curl -s -K - -o /dev/null -w '%{http_code}' https://api.scaleway.ai/v1/models || true)
case "$CODE" in
  200) echo "Clé acceptée." ;;
  401|403) echo "Clé refusée par Scaleway (HTTP $CODE). Vérifiez la Secret Key et ses droits (GenerativeApisFullAccess)."; exit 1 ;;
  *) echo "Scaleway ne répond pas comme prévu (HTTP $CODE). La clé est enregistrée quand même." ;;
esac
cp -p "$F" "$F.sauvegarde-$(date +%Y%m%d-%H%M%S)"
JULIE_F="$F" CLE="$CLE" MAX="$MAX" python3 - <<'PY'
import os
f = os.environ["JULIE_F"]
q = lambda v: '"' + v.replace("\\", "\\\\").replace('"', '\\"') + '"'
nouveaux = {"JULIE_IA_CLE": q(os.environ["CLE"]), "JULIE_IA_MAX_MINUTES_JOUR": os.environ["MAX"]}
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
systemctl restart julie 2>/dev/null && echo "Julie redémarrée avec la clé IA." || echo "Redémarrez Julie : systemctl restart julie"
echo "Activez ensuite l'analyse dans chaque hôtel : Réglages > Analyse des conversations."
