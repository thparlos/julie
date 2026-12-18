#!/usr/bin/env bash
# Julie AI : installe ou met à jour l'application. À lancer en root depuis le dossier dézippé :
#   bash serveur/deployer.sh
set -euo pipefail
ICI="$(cd "$(dirname "$0")/.." && pwd)"
# Lecture des seules variables utiles, sans exécuter le fichier
val() { grep -m1 "^$1=" /etc/julie/julie.env | cut -d= -f2- | sed 's/^"//; s/"$//'; }
JULIE_DB_PROPRIO="$(val JULIE_DB_PROPRIO)"
JULIE_DOMAINE="$(val JULIE_DOMAINE)"
JULIE_ANCIEN_DOMAINE="$(val JULIE_ANCIEN_DOMAINE || true)"
echo "== Copie du code"
rsync -a --delete --exclude '__pycache__' "$ICI/app/" /opt/julie/app/ 2>/dev/null || { rm -rf /opt/julie/app; cp -r "$ICI/app" /opt/julie/app; }
mkdir -p /opt/julie/db && cp "$ICI"/db/*.sql /opt/julie/db/
cp "$ICI"/serveur/tester-email.sh /opt/julie/tester-email.sh
cp "$ICI"/serveur/relancer-historique.sh /opt/julie/relancer-historique.sh
chown -R root:julie /opt/julie/app && chmod -R g+rX,o-rwx /opt/julie/app
echo "== Environnement Python"
[ -d /opt/julie/venv ] || python3 -m venv /opt/julie/venv
/opt/julie/venv/bin/pip install -q --upgrade pip
/opt/julie/venv/bin/pip install -q -r /opt/julie/app/requirements.txt
echo "== Migrations de la base"
# Toutes les migrations après 0001 (créée à l'installation), dans l'ordre : 0002 … 0009, 0010, 0011…
for f in $(ls /opt/julie/db/[0-9][0-9][0-9][0-9]_*.sql | sort); do
  case "$(basename "$f")" in 0001_*) continue ;; esac
  echo "   $(basename "$f")"
  psql "$JULIE_DB_PROPRIO" -v ON_ERROR_STOP=1 -q -f "$f"
done
echo "== Service systemd"
cat > /etc/systemd/system/julie.service <<FIN
[Unit]
Description=Julie AI
After=network-online.target
Wants=network-online.target

[Service]
User=julie
Group=julie
WorkingDirectory=/opt/julie/app
EnvironmentFile=/etc/julie/julie.env
ExecStart=/opt/julie/venv/bin/uvicorn main:app --host 127.0.0.1 --port 8000 --proxy-headers --forwarded-allow-ips 127.0.0.1
Restart=always
RestartSec=3
NoNewPrivileges=true
PrivateTmp=true
ProtectSystem=strict
ProtectHome=true

[Install]
WantedBy=multi-user.target
FIN
systemctl daemon-reload
systemctl enable --now julie
systemctl restart julie
echo "== Caddy (HTTPS)"
cat > /etc/caddy/Caddyfile <<FIN
$JULIE_DOMAINE {
    encode gzip
    header {
        Strict-Transport-Security "max-age=31536000"
        X-Content-Type-Options nosniff
        X-Frame-Options DENY
        Referrer-Policy same-origin
    }
    reverse_proxy 127.0.0.1:8000
}
FIN
case "$JULIE_DOMAINE" in
  www.*|*.scw.cloud) ;;
  *) cat >> /etc/caddy/Caddyfile <<FIN

www.$JULIE_DOMAINE {
    redir https://$JULIE_DOMAINE{uri} permanent
}
FIN
  ;;
esac
if [ -n "$JULIE_ANCIEN_DOMAINE" ] && [ "$JULIE_ANCIEN_DOMAINE" != "$JULIE_DOMAINE" ]; then
  cat >> /etc/caddy/Caddyfile <<FIN

$JULIE_ANCIEN_DOMAINE {
    redir https://$JULIE_DOMAINE{uri} permanent
}
FIN
fi
systemctl reload caddy || systemctl restart caddy
sleep 3
if curl -fsS http://127.0.0.1:8000/sante >/dev/null; then
  echo "Julie tourne. Ouvrez https://$JULIE_DOMAINE"
else
  echo "Julie ne répond pas encore. Journal : journalctl -u julie -n 50"
fi
