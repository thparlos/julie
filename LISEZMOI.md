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
