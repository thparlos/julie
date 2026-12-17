# Julie AI — plateforme en ligne (tranche 1)

Contenu : `app/` (FastAPI + pages), `db/` (schéma PostgreSQL), `serveur/` (scripts d'installation).

Déploiement sur le serveur Scaleway (en root) :
1. `bash serveur/installer.sh` (une seule fois : système, pare-feu, Caddy)
2. `bash serveur/configurer.sh` (une seule fois : mots de passe de la base et clés, saisis sans affichage)
3. `bash serveur/deployer.sh` (à chaque nouvelle version)

Fonctionnalités : comptes (mot de passe ou code de connexion à 8 chiffres reçu par e-mail, valable 15 minutes), espaces hôtel et prestataire, rôles par hôtel
(Administration, Consultation, Intégration), invitations dans les deux sens, intégration Yeastar en 4 étapes
(PBX propre ou mutualisé, choix des numéros et postes), collecte toutes les 5 minutes, liste des appels
et 4 chiffres clés. Les numéros appelants ne sont jamais stockés en clair.

## E-mails et nom de domaine (callplot.io)

Les e-mails (confirmation d'adresse, lien de connexion, mot de passe oublié, invitations, standard connecté)
partent de `noreply@callplot.io`, en texte et en HTML, par SMTP. Service conseillé : Scaleway Transactional
Email (OVH filtre les envois SMTP venant du serveur Scaleway). Brevo et la boîte OVH restent possibles.
Sans SMTP configuré, les e-mails sont seulement écrits dans le journal (`journalctl -u julie`).

1. `bash serveur/configurer-email.sh` : domaine du site, adresse d'envoi, service d'envoi et ses identifiants
   (saisis sans affichage). L'ancien domaine Scaleway est gardé et redirige vers le nouveau.
2. `bash serveur/deployer.sh` : met à jour HTTPS (Caddy demande le certificat tout seul) et redémarre Julie.
3. `bash /opt/julie/tester-email.sh vous@exemple.fr` : envoie un e-mail d'essai et affiche l'erreur s'il y en a une.

Vérification de l'adresse obligatoire : après l'inscription, la personne ne voit que la page « Vérifiez votre e-mail » tant qu'elle n'y a pas saisi le code à 8 chiffres reçu par e-mail (valable 1 h, 5 essais par code, nouveau code au plus une fois par minute, adresse modifiable). Pas de lien dans cet e-mail : les filtres de messagerie (Outlook Safe Links, antivirus) ouvraient le lien avant la personne et le rendaient « expiré ». L'essai gratuit démarre à la vérification. Une personne qui s'inscrit depuis une invitation reçue à la même adresse est vérifiée d'office. Les comptes qui existaient avant cette mise à jour sont considérés comme vérifiés.

## Analyses demandées par e-mail (rapport@callplot.io)

Une personne inscrite écrit sa question à `rapport@callplot.io` depuis l'adresse de son compte ; les personnes en À
ou en copie reçoivent aussi le PDF (10 au plus). Le texte de l'e-mail est la demande, comme dans Nouvelle analyse
(« du 1er juillet au 5 décembre », « pendant les vacances de la Toussaint » ; sinon les 7 derniers jours).

1. Créer la boîte `rapport@callplot.io` chez l'hébergeur des e-mails du domaine (OVH : même endroit que support@).
2. `bash serveur/configurer-rapport.sh` : adresse, serveur IMAP (OVH : `ssl0.ovh.net`) et mot de passe ; la connexion
   est testée avant d'enregistrer, puis le site redémarre. La boîte est relevée toutes les minutes.

Sécurité (`app/demandes_email.py`, table `demandes_email`) :
- l'expéditeur doit être prouvé : signature DKIM valide d'un domaine aligné sur l'adresse « From » (règle DMARC).
  Gmail, Outlook.com, OVH et la plupart des messageries signent. Microsoft 365 sans DKIM sur le domaine du client ne
  passe pas : si le serveur de réception écrit un `Authentication-Results` fiable, mettre son nom dans
  `JULIE_RAPPORT_AUTH_SERVEUR` pour accepter aussi son `dmarc=pass`. Sans preuve, aucune donnée n'est envoyée (le
  vrai titulaire reçoit un avertissement, une fois par jour au plus) ;
- compte confirmé et rôle Consultation ou Administration ; plusieurs organisations : son nom dans l'objet ;
- forfait, suspension et `JULIE_RAPPORT_MAX_JOUR` (20 analyses par personne sur 24 h) respectés ;
- réponses automatiques, rebonds, listes et e-mails de CallPlot ignorés ; chaque e-mail n'est traité qu'une fois
  (consulter la boîte dans un webmail ne gêne pas) ;
- `JULIE_RAPPORT_COPIE` : `tous` (par défaut), `membres` (seulement les membres de l'organisation) ou `admin`
  (externes seulement si l'expéditeur a le rôle Administration).

## Assistant (bulle en bas à droite)

Sur toutes les pages d'une organisation, une bulle ouvre l'assistant CallPlot (pas pour un rôle Intégration seul,
comme un prestataire invité pour connecter le standard : il ne voit pas les statistiques). La personne écrit ce qu'elle veut
(« un CR envoyé par mail tous les lundis avec les conversations », « combien d'appels manqués cette semaine ? »,
« inviter un collègue ») et l'assistant :
- **agit** après confirmation : programmer un envoi automatique (fréquence, jour, heure, destinataires, compte rendu
  complet ou analyse personnalisée, téléphones), mettre en pause, reprendre ou supprimer un envoi, lancer une
  Nouvelle analyse, générer et envoyer un compte rendu tout de suite. Chaque action s'affiche dans une carte avec
  « Confirmer » : rien n'est enregistré avant le clic. La proposition est signée, liée à la personne et à
  l'organisation, valable 1 h et utilisable une fois ; les droits sont revérifiés à la confirmation ;
- **répond** avec les chiffres clés (7 derniers jours, aujourd'hui, 30 jours) ;
- **emmène** sur la bonne page (bouton), en ne proposant que les pages permises par les rôles de la personne.

Code : `app/assistant.py` (outils et règles), routes `/h/<id>/assistant` et `/h/<id>/assistant/confirmer` dans
`main.py`, `app/static/assistant.js`. Même modèle que les analyses (Scaleway, `JULIE_IA_SYNTHESE_MODELE`) avec appels
d'outils ; il ne voit ni audio, ni transcription, ni numéro. Sans clé IA ou si le service ne répond pas, un lecteur
simple reconnaît les envois programmés et les pages courantes. 40 messages par personne et par 10 minutes.
Tests : `python tests/test_assistant.py` (après `test_parcours.py`, même base).

## Historique des appels et aides

À la connexion, CallPlot récupère les 30 derniers jours. Depuis l'étape « Téléphones » de l'intégration ou la page Intégrations, on peut remonter jusqu'à 3, 6, 12 ou 24 mois : l'import se fait en arrière-plan, des appels les plus récents aux plus anciens (les statistiques récentes sont là en quelques minutes), et un e-mail prévient quand il est terminé, par lots (`JULIE_IMPORT_SECONDES`, 120 s par tour ; `JULIE_IMPORT_PAUSE_S`, 0,5 s entre deux pages), avec une barre de progression. Pour un standard mutualisé, seuls les appels des numéros et postes de l'organisation sont importés. Les anciens appels ne sont jamais transcrits automatiquement : Réglages → « Analyser des appels passés » (7, 30 ou 90 jours) affiche une estimation des heures avant confirmation. Si l'analyse est activée mais que les enregistrements n'arrivent pas, une alerte et une notification (client et prestataire) renvoient au guide pas à pas d'activation de l'enregistrement dans Yeastar.

## Collecte complète du standard et bilans

- **Organisation du standard** (relue à l'intégration puis chaque jour) : postes, files d'attente et groupes d'appel
  avec leurs membres, menus vocaux avec la destination de chaque touche, routes entrantes (quel numéro arrive où,
  en heures d'ouverture, hors horaires et jours fériés). Files, groupes et menus sont suivis comme des téléphones ;
  une file ou un groupe prend tout seul le nom (service) de ses membres quand ils portent tous le même.
- **Ne pas importer** : un poste de test reste listé mais les appels qui ne passent que par lui sont ignorés (et
  ceux déjà importés sont retirés).
- **Rapports Yeastar** (`call_report/detail`) des files d'attente (attente, abandon, agent) et du menu vocal (touche
  pressée), lus jour par jour et reliés aux appels ; aujourd'hui est relu toutes les 30 minutes. Le journal garde
  aussi les événements de chaque étape (transferts…), le temps passé dans le menu vocal et qui a raccroché.
- **Vacances scolaires et jours fériés** : calendriers publics (education.gouv.fr, api.gouv.fr) relus chaque
  semaine. Rien à régler : il suffit d'écrire dans la demande « pendant les vacances de la Toussaint » (au besoin
  « 2025 » ou « zone A » ; sans zone, toutes zones réunies) ou « pendant et hors vacances ».
- **Bilan détaillé** (`bilan.py`), joint à chaque compte rendu et analyse : volumes et attentes par service, jour
  et heure, transferts comparés aux appels directs (attente après transfert, temps total depuis le début de
  l'appel), sujets et langues par créneau, demandes non résolues au premier échange (autre service ou rappel du
  client), files et menu vocal, même période un an avant, et pendant / hors vacances quand la demande en parle. Calculé par CallPlot ; l'IA
  ne fait que commenter.
- **Période en toutes lettres** : « du 1er juillet au 5 décembre » ou « pendant les vacances de la Toussaint » dans
  une Nouvelle analyse remplace le raccourci de période (sauf dates choisies dans le formulaire).
- Pas récupérés, volontairement : contacts et annuaire, messageries vocales, réglages système.

## Back office

Réservé aux adresses de `JULIE_ADMINS` (réglées par `bash serveur/configurer-support.sh`), sur **/admin** (lien « Back office CallPlot » dans le menu du compte) : tableau de bord, organisations (recherche, fiche détaillée), prestataires, standards, support, intégrations demandées et journal. Actions manuelles confirmées et journalisées : prolonger un essai, activer ou changer une formule (sans paiement enregistré), suspendre ou réactiver un compte, renvoyer l'e-mail de vérification. Un compte suspendu n'a plus accès qu'à l'export et au support.

## Analyse des conversations (transcriptions)

Pour chaque appel décroché, Julie récupère l'enregistrement sur le PBX Yeastar, le transcrit (Whisper) puis en écrit
une synthèse anonymisée avec ses sujets et ses langues (Mistral Small). Les deux modèles tournent chez Scaleway
Generative APIs, à Paris. La transcription brute n'est pas gardée. Coût estimé : environ 0,3 centime par minute de
conversation, plafonné par jour.

**Récupération et tampon.** Le standard Yeastar ne garde qu'un nombre limité de minutes d'enregistrement (500 min par
exemple) ; plein, il efface les plus anciens. Toutes les 5 minutes, Julie télécharge les nouveaux enregistrements, sans
tenir compte du plafond d'analyse, et les garde chiffrés (AES-256-GCM, clé dérivée de `JULIE_CHIFFREMENT`) dans la table
privée `tampon_audio`, illisible par le site. L'analyse suit à son rythme ; l'audio est supprimé dès l'appel analysé,
et au plus tard après `JULIE_TAMPON_HEURES` (48 h) s'il n'a pas pu l'être (plafond journalier) : l'appel passe alors en
« non analysé ». Désactiver l'analyse supprime aussitôt l'audio en attente. `JULIE_TAMPON_MAX_MO` (5000) protège le
serveur ; `JULIE_RECUP_PAR_TOUR` (300) appels récupérés par passage. L'API Yeastar P-Series ne permet pas de supprimer
un enregistrement : Julie n'efface rien sur le standard. Une fois par heure, Julie additionne les durées des
enregistrements gardés par le standard : la page Intégrations affiche ce remplissage face à la capacité saisie
(500 min par défaut) et une alerte (cloche et e-mail, une fois par semaine) part au-delà de `JULIE_ENREG_ALERTE_PCT` (90 %).

1. Console Scaleway > IAM > Clés API : créer une clé (droit `GenerativeApisFullAccess`) et copier la Secret Key.
2. `bash serveur/deployer.sh` (nouvelle version), puis `bash serveur/configurer-ia.sh` : saisit la clé sans
   l'afficher, la vérifie, fixe le plafond de minutes par jour et redémarre Julie.
3. Dans Yeastar : activer l'enregistrement des appels (Fonctions d'appel > Enregistrement) pour les postes concernés.
4. Sur callplot.io : Réglages du tableau de bord > Analyse des conversations > cocher la case. La consommation du mois
   s'affiche sous la case.

Passer à un serveur auto-hébergé plus tard : mettre dans `/etc/julie/julie.env` les adresses
`JULIE_IA_TRANSCRIPTION_URL` / `JULIE_IA_SYNTHESE_URL` et les modèles `JULIE_IA_TRANSCRIPTION_MODELE` /
`JULIE_IA_SYNTHESE_MODELE` d'un serveur compatible OpenAI (faster-whisper-server, llama.cpp, vLLM).

Tests (PostgreSQL local sur le port 5499) : `python tests/test_parcours.py` puis, chacun sur une base neuve,
`python tests/test_transcriptions.py`, `python tests/test_collecte_complete.py` et `python tests/test_tampon_audio.py`.

## Support et conservation des données

- **Support** : les clients écrivent depuis la page Support ; chaque demande a une référence (S-00001) et un statut
  (en attente, en cours, résolue), suivi dans « Mes demandes ». `bash serveur/configurer-support.sh` règle les
  administrateurs CallPlot (`JULIE_ADMINS`), qui répondent et changent le statut sur `/admin/support`, et l'adresse qui
  reçoit les nouvelles demandes (`JULIE_EMAIL_SUPPORT`). Le client est prévenu (cloche et e-mail) à chaque réponse.
- **Conservation** : 90 jours après la fin d'un abonnement (ou d'un essai non suivi), les données de l'organisation sont
  supprimées ; rappels à J-30 et J-7 (cloche et e-mail, avec l'export). L'organisation et ses factures sont gardées,
  chaque suppression est journalisée (table `suppressions_donnees`). Le passage tourne une fois par heure avec la
  collecte. Pour voir ce qui serait fait sans rien toucher :
  `cd /opt/julie/app && sudo -u julie bash -c 'set -a; . /etc/julie/julie.env; /opt/julie/venv/bin/python conservation.py'`
  (ajouter `--reel` après `conservation.py` pour l'exécuter vraiment).
