#!/usr/bin/env bash
# Julie AI : préparation du serveur (Ubuntu 24.04, Scaleway DEV1-S)
# À lancer une seule fois, en root :  bash installer.sh
set -euo pipefail

echo "== Mises à jour du système"
apt-get update -y
DEBIAN_FRONTEND=noninteractive apt-get upgrade -y
DEBIAN_FRONTEND=noninteractive apt-get install -y \
  python3-venv python3-pip postgresql-client rsync ufw fail2ban unattended-upgrades \
  debian-keyring debian-archive-keyring apt-transport-https curl gnupg

echo "== Mises à jour de sécurité automatiques"
dpkg-reconfigure -f noninteractive unattended-upgrades

echo "== Caddy (site en HTTPS avec certificat automatique)"
if ! command -v caddy >/dev/null; then
  curl -1sLf 'https://dl.cloudsmith.io/public/caddy/stable/gpg.key' | gpg --dearmor -o /usr/share/keyrings/caddy-stable-archive-keyring.gpg
  curl -1sLf 'https://dl.cloudsmith.io/public/caddy/stable/debian.deb.txt' > /etc/apt/sources.list.d/caddy-stable.list
  apt-get update -y && apt-get install -y caddy
fi

echo "== Utilisateur système julie et dossier de l'application"
id julie >/dev/null 2>&1 || useradd --system --create-home --home-dir /opt/julie --shell /usr/sbin/nologin julie
mkdir -p /opt/julie/app /etc/julie
chmod 750 /etc/julie && chown root:julie /etc/julie

echo "== Pare-feu : seulement SSH, HTTP et HTTPS"
ufw allow OpenSSH
ufw allow 80/tcp
ufw allow 443/tcp
ufw --force enable

echo "== SSH : connexion par clé uniquement"
sed -i 's/^#\?PasswordAuthentication .*/PasswordAuthentication no/' /etc/ssh/sshd_config
systemctl reload ssh || systemctl reload sshd

echo "== Fuseau horaire"
timedatectl set-timezone Europe/Paris

echo "Terminé. Le serveur est prêt à recevoir Julie."
