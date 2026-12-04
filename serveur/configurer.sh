#!/usr/bin/env bash
# Julie AI : crée /etc/julie/julie.env. Les mots de passe sont saisis ici, jamais affichés.
# À lancer en root :  bash configurer.sh
set -euo pipefail
F=/etc/julie/julie.env
mkdir -p /etc/julie
if [ -f "$F" ]; then
  read -rp "$F existe déjà. Le remplacer ? (oui/non) " r; [ "$r" = "oui" ] || exit 0
fi
read -rp "Adresse privée de la base [172.16.12.3] : " HOTE; HOTE=${HOTE:-172.16.12.3}
read -rp "Nom de domaine du site [callplot.io] : " DOMAINE
DOMAINE=${DOMAINE:-callplot.io}
read -rsp "Mot de passe de julie_admin : " MDP_ADMIN; echo
read -rsp "Mot de passe de julie_web : " MDP_WEB; echo
enc() { python3 -c 'import sys, urllib.parse; print(urllib.parse.quote(sys.argv[1], safe=""))' "$1"; }
cle() { python3 -c 'import secrets; print(secrets.token_urlsafe(48))'; }
fernet() { python3 -c 'import base64, os; print(base64.urlsafe_b64encode(os.urandom(32)).decode())'; }
umask 027
cat > "$F" <<FIN
JULIE_DB_PROPRIO=postgresql://julie_admin:$(enc "$MDP_ADMIN")@$HOTE:5432/julie?sslmode=require
JULIE_DB_WEB=postgresql://julie_web:$(enc "$MDP_WEB")@$HOTE:5432/julie?sslmode=require
JULIE_SECRET=$(cle)
JULIE_CHIFFREMENT=$(fernet)
JULIE_HMAC=$(cle)
JULIE_URL=https://$DOMAINE
JULIE_DOMAINE=$DOMAINE
# E-mails (boîte OVH noreply@ du domaine) : mettre le mot de passe pour activer l'envoi,
# sinon les liens sont seulement écrits dans le journal. Test : bash serveur/tester-email.sh vous@exemple.fr
JULIE_SMTP_HOTE=ssl0.ovh.net
JULIE_SMTP_PORT=465
JULIE_SMTP_UTILISATEUR=noreply@$DOMAINE
JULIE_SMTP_MOT_DE_PASSE=
JULIE_EXPEDITEUR="Julie <noreply@$DOMAINE>"
FIN
chown root:julie "$F"; chmod 640 "$F"
echo "Configuration écrite dans $F (lisible seulement par root et julie)."
echo "IMPORTANT : sauvegardez la ligne JULIE_CHIFFREMENT dans votre gestionnaire de mots de passe."
echo "Sans elle, les secrets Yeastar enregistrés ne pourront plus être déchiffrés."
