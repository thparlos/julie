# Julie AI — plateforme en ligne (tranche 1)

Contenu : `app/` (FastAPI + pages), `db/` (schéma PostgreSQL), `serveur/` (scripts d'installation).

Déploiement sur le serveur Scaleway (en root) :
1. `bash serveur/installer.sh` (une seule fois : système, pare-feu, Caddy)
2. `bash serveur/configurer.sh` (une seule fois : mots de passe de la base et clés, saisis sans affichage)
3. `bash serveur/deployer.sh` (à chaque nouvelle version)

Fonctionnalités : comptes (mot de passe ou lien magique), espaces hôtel et prestataire, rôles par hôtel
(Administration, Consultation, Intégration), invitations dans les deux sens, intégration Yeastar en 4 étapes
(PBX propre ou mutualisé, choix des numéros et postes), collecte toutes les 5 minutes, liste des appels
et 4 chiffres clés. Les numéros appelants ne sont jamais stockés en clair. L'audio n'est pas encore traité.

## E-mails et nom de domaine (callplot.io)

Les e-mails (confirmation d'adresse, lien de connexion, mot de passe oublié, invitations, standard connecté)
partent de `noreply@callplot.io`, en texte et en HTML, par SMTP. Service conseillé : Scaleway Transactional
Email (OVH filtre les envois SMTP venant du serveur Scaleway). Brevo et la boîte OVH restent possibles.
Sans SMTP configuré, les e-mails sont seulement écrits dans le journal (`journalctl -u julie`).

1. `bash serveur/configurer-email.sh` : domaine du site, adresse d'envoi, service d'envoi et ses identifiants
   (saisis sans affichage). L'ancien domaine Scaleway est gardé et redirige vers le nouveau.
2. `bash serveur/deployer.sh` : met à jour HTTPS (Caddy demande le certificat tout seul) et redémarre Julie.
3. `bash /opt/julie/tester-email.sh vous@exemple.fr` : envoie un e-mail d'essai et affiche l'erreur s'il y en a une.
