-- Julie AI : schéma de la plateforme en ligne (tranche 1)
-- Base : PostgreSQL géré Scaleway (région Paris). Reprend le modèle v1 validé (db.py v0.5)
-- et ajoute les comptes, les rôles par hôtel, les prestataires et les PBX mutualisés.
-- Règle d'or : toutes les tables ont la sécurité par ligne (RLS) activée.
-- Confidentialité (décision du 4 décembre 2026) : l'audio est supprimé dès qu'il est traité.
-- On ne garde ni audio, ni transcription brute, ni numéro d'appelant en clair :
-- seulement les métadonnées utiles aux statistiques et une synthèse anonymisée.
-- Deux connexions : la collecte Yeastar se connecte avec le propriétaire des tables
-- (julie_admin, non soumis à la RLS) ; le site web se connecte avec julie_web, soumis
-- à la RLS, et indique l'utilisateur connecté par transaction :
--   set local julie.uid = '<uuid>';

create extension if not exists pgcrypto;

-- ---------------------------------------------------------------------------
-- 1. Espaces et comptes
-- ---------------------------------------------------------------------------
-- Un e-mail = un compte. Les mots de passe sont hachés (argon2) par le serveur.
create table utilisateurs (
  id          uuid primary key default gen_random_uuid(),
  email       text not null,
  nom         text,
  mot_de_passe_hash text,           -- vide si la personne n'utilise que les liens magiques
  email_verifie_le timestamptz,
  cree_le     timestamptz not null default now()
);
create unique index utilisateurs_email on utilisateurs (lower(email));

-- Liens magiques, réinitialisation de mot de passe : jeton haché, usage unique, court.
create table jetons_connexion (
  jeton_hash  text primary key,
  utilisateur_id uuid not null references utilisateurs(id) on delete cascade,
  usage       text not null check (usage in ('lien_magique', 'reinitialisation', 'verification')),
  expire_le   timestamptz not null,
  utilise_le  timestamptz
);

-- Utilisateur connecté, transmis par le serveur web pour la transaction en cours
create or replace function utilisateur_courant() returns uuid
language sql stable as $$
  select nullif(current_setting('julie.uid', true), '')::uuid
$$;

create table hotels (
  id          uuid primary key default gen_random_uuid(),
  nom         text not null,
  fuseau      text not null default 'Europe/Paris',
  cree_par    uuid references utilisateurs(id),
  cree_le     timestamptz not null default now()
);

create table prestataires (
  id          uuid primary key default gen_random_uuid(),
  nom         text not null,
  cree_par    uuid references utilisateurs(id),
  cree_le     timestamptz not null default now()
);

-- Rôles possibles sur un hôtel
create domain role_hotel as text check (value in ('administration', 'consultation', 'integration'));

-- Une personne membre d'un hôtel (directrice, réception, ou prestataire indépendant)
create table membres_hotel (
  hotel_id    uuid not null references hotels(id) on delete cascade,
  user_id     uuid not null references utilisateurs(id) on delete cascade,
  roles       role_hotel[] not null,
  ajoute_le   timestamptz not null default now(),
  primary key (hotel_id, user_id)
);

-- Une personne membre d'une entreprise prestataire
create table membres_prestataire (
  prestataire_id uuid not null references prestataires(id) on delete cascade,
  user_id     uuid not null references utilisateurs(id) on delete cascade,
  admin       boolean not null default false,
  primary key (prestataire_id, user_id)
);

-- Accès d'une entreprise prestataire à un hôtel : tous ses collaborateurs en héritent.
-- Rien n'est actif sans l'accord de l'hôtel (invitation de l'hôtel ou demande acceptée).
create table acces_prestataire (
  hotel_id    uuid not null references hotels(id) on delete cascade,
  prestataire_id uuid not null references prestataires(id) on delete cascade,
  roles       role_hotel[] not null,
  statut      text not null default 'en_attente' check (statut in ('en_attente', 'actif', 'refuse', 'retire')),
  accorde_par uuid references utilisateurs(id),   -- membre de l'hôtel qui a donné son accord
  accorde_le  timestamptz,
  primary key (hotel_id, prestataire_id)
);

-- Invitations par lien (valables quelques jours). Le jeton est stocké haché.
create table invitations (
  id          uuid primary key default gen_random_uuid(),
  sens        text not null check (sens in ('hotel_invite', 'prestataire_propose')),
  hotel_id    uuid not null references hotels(id) on delete cascade,
  prestataire_id uuid references prestataires(id) on delete cascade,
  email       text not null,
  roles       role_hotel[] not null,
  jeton_hash  text not null unique,
  invite_par  uuid not null references utilisateurs(id),
  expire_le   timestamptz not null default now() + interval '7 days',
  accepte_le  timestamptz,
  accepte_par uuid references utilisateurs(id)
);

-- Vrai si l'utilisateur connecté a ce rôle sur l'hôtel, directement ou via son entreprise.
create or replace function a_role(h uuid, r text) returns boolean
language sql stable security definer set search_path = public as $$
  select exists (
    select 1 from membres_hotel m
    where m.hotel_id = h and m.user_id = utilisateur_courant() and r = any(m.roles::text[])
  ) or exists (
    select 1 from acces_prestataire a
    join membres_prestataire mp on mp.prestataire_id = a.prestataire_id
    where a.hotel_id = h and a.statut = 'actif' and mp.user_id = utilisateur_courant()
      and r = any(a.roles::text[])
  );
$$;

create or replace function est_membre_prestataire(p uuid, admin_requis boolean default false) returns boolean
language sql stable security definer set search_path = public as $$
  select exists (
    select 1 from membres_prestataire
    where prestataire_id = p and user_id = utilisateur_courant() and (admin or not admin_requis)
  );
$$;

-- ---------------------------------------------------------------------------
-- 2. Connexions PBX, numéros et postes
-- ---------------------------------------------------------------------------
-- Une connexion appartient soit à un hôtel (PBX propre), soit à un prestataire (PBX mutualisé).
-- Le Client Secret est chiffré par le serveur avec une clé gardée hors de la base.
create table pbx_connexions (
  id          bigint generated always as identity primary key,
  hotel_id    uuid references hotels(id) on delete cascade,
  prestataire_id uuid references prestataires(id) on delete cascade,
  nom         text not null default 'PBX',
  hote        text not null,
  client_id   text not null,
  secret_chiffre bytea,             -- chiffré par le serveur (clé hors base) ; jamais lu par le site
  frontiere   text,                 -- uid le plus récent d'une collecte complète
  connecte_le timestamptz,
  check ((hotel_id is null) <> (prestataire_id is null))
);

create table services (
  id          bigint generated always as identity primary key,
  hotel_id    uuid not null references hotels(id) on delete cascade,
  nom         text not null,
  unique (hotel_id, nom)
);

-- Numéros entrants (SDA) d'un PBX attribués à un hôtel. Seuls ceux-là sont importés.
create table numeros (
  id          bigint generated always as identity primary key,
  connexion_id bigint not null references pbx_connexions(id) on delete cascade,
  hotel_id    uuid not null references hotels(id) on delete cascade,
  numero      text not null,
  ligne       text,                 -- trunk Yeastar
  unique (connexion_id, numero)     -- un numéro n'appartient qu'à un seul hôtel
);

create table postes (
  id          bigint generated always as identity primary key,
  connexion_id bigint not null references pbx_connexions(id) on delete cascade,
  hotel_id    uuid not null references hotels(id) on delete cascade,
  numero      text not null,
  nom_yeastar text,
  service_id  bigint references services(id) on delete set null,
  valable_du  date not null default '0001-01-01',
  valable_au  date,
  detecte_le  timestamptz,
  unique (connexion_id, numero, valable_du)   -- un poste n'appartient qu'à un seul hôtel à la fois
);

-- ---------------------------------------------------------------------------
-- 3. Appels (repris de db.py v0.5)
-- ---------------------------------------------------------------------------
create table appels (
  id          bigint generated always as identity primary key,
  hotel_id    uuid not null references hotels(id) on delete cascade,
  connexion_id bigint references pbx_connexions(id) on delete set null,
  uid         text not null,
  debut       timestamp,            -- heure locale du PBX
  heure_yeastar text,
  type        text,                 -- Inbound | Outbound | Internal
  origine_empreinte text,          -- HMAC du numéro appelant : repère les rappels sans garder le numéro
  destination text,
  did         text,
  statut_final text,
  nb_etapes   int,
  duree_s     int,
  attente_s   int,
  traitement_s int,
  importe_le  timestamptz not null default now(),
  unique (connexion_id, uid)
);
create index appels_debut on appels (hotel_id, debut);

create table etapes (
  id          bigint generated always as identity primary key,
  appel_id    bigint not null references appels(id) on delete cascade,
  numero      int not null,
  heure       text,
  de          text,
  vers        text,
  vers_numero text,
  poste_id    bigint references postes(id) on delete set null,
  service_id  bigint references services(id) on delete set null,
  statut      text,
  sonnerie_s  int,
  conversation_s int,
  attente_s   int,
  messagerie  boolean not null default false,
  decroche_humain boolean not null default false,
  unique (appel_id, numero)
);
create index etapes_service on etapes (service_id);

create table evenements (
  id          bigint generated always as identity primary key,
  etape_id    bigint not null references etapes(id) on delete cascade,
  numero      int not null,
  heure       text,
  type        text,
  nom         text,
  contenu     text,
  unique (etape_id, numero)
);

-- Suivi du traitement de l'audio. Le fichier ne passe que par un tampon technique
-- (stockage privé « tampon_audio », illisible par les utilisateurs) le temps de la
-- transcription, puis il est supprimé. La transcription brute reste en mémoire.
create table traitements_audio (
  id          bigint generated always as identity primary key,
  hotel_id    uuid not null references hotels(id) on delete cascade,
  appel_id    bigint not null unique references appels(id) on delete cascade,
  duree_s     int,
  statut      text not null default 'attendu'
              check (statut in ('attendu', 'en_cours', 'traite', 'absent', 'erreur')),
  essais      int not null default 0,
  erreur      text,
  audio_supprime_le timestamptz,   -- preuve de suppression
  maj_le      timestamptz
);

-- Ce qui reste d'un appel : une synthèse anonymisée (noms, numéros, e-mails,
-- numéros de réservation ou de carte retirés avant l'enregistrement).
create table syntheses (
  id          bigint generated always as identity primary key,
  appel_id    bigint not null unique references appels(id) on delete cascade,
  hotel_id    uuid not null references hotels(id) on delete cascade,
  langue      text,
  resume      text not null,
  issue       text,               -- ex. renseigné, réservation prise, rappel nécessaire
  moteur      text,
  cree_le     timestamptz not null default now()
);

create table sujets_catalogue (
  id          bigint generated always as identity primary key,
  hotel_id    uuid not null references hotels(id) on delete cascade,
  code        text not null,
  libelle     text not null,
  service_id  bigint references services(id) on delete set null,
  exemples    text,
  statut      text not null default 'valide' check (statut in ('valide', 'propose')),
  unique (hotel_id, code)
);

create table sujets (
  id          bigint generated always as identity primary key,
  appel_id    bigint not null references appels(id) on delete cascade,
  sujet_id    bigint references sujets_catalogue(id) on delete set null,
  service_id  bigint references services(id) on delete set null,
  extrait     text,               -- reformulation anonymisée, jamais une citation brute
  unique (appel_id, sujet_id)
);

create table rapports (
  id          bigint generated always as identity primary key,
  hotel_id    uuid not null references hotels(id) on delete cascade,
  auteur      uuid references utilisateurs(id),
  demande     text,
  filtres_json jsonb,
  resultats_json jsonb,
  texte       text,
  cree_le     timestamptz not null default now()
);

create table collectes (
  id          bigint generated always as identity primary key,
  connexion_id bigint references pbx_connexions(id) on delete cascade,
  debut       timestamptz,
  fin         timestamptz,
  nouveaux    int,
  audios      int,
  erreur      text
);

-- ---------------------------------------------------------------------------
-- 4. Sécurité par ligne
-- ---------------------------------------------------------------------------
do $$ declare t text; begin
  foreach t in array array['utilisateurs','jetons_connexion','hotels','prestataires','membres_hotel','membres_prestataire','acces_prestataire',
    'invitations','pbx_connexions','services','numeros','postes','appels','etapes','evenements',
    'traitements_audio','syntheses','sujets_catalogue','sujets','rapports','collectes'] loop
    execute format('alter table %I enable row level security', t);
  end loop;
end $$;

-- Comptes : chacun ne voit que sa propre fiche ; les jetons ne sont lisibles que par le serveur
create policy voir_soi on utilisateurs for select using (id = utilisateur_courant());

-- Espaces : on voit un hôtel dès qu'on y a un rôle, une entreprise dès qu'on en est membre
create policy voir_hotel on hotels for select using (
  a_role(id, 'administration') or a_role(id, 'consultation') or a_role(id, 'integration'));
create policy modifier_hotel on hotels for update using (a_role(id, 'administration'));
create policy voir_prestataire on prestataires for select using (est_membre_prestataire(id));
create policy modifier_prestataire on prestataires for update using (est_membre_prestataire(id, true));

-- Membres et accès : gérés par l'administration de l'hôtel ; chacun voit sa propre ligne
create policy voir_membres on membres_hotel for select using (user_id = utilisateur_courant() or a_role(hotel_id, 'administration'));
create policy gerer_membres on membres_hotel for all using (a_role(hotel_id, 'administration')) with check (a_role(hotel_id, 'administration'));
create policy voir_equipe on membres_prestataire for select using (est_membre_prestataire(prestataire_id));
create policy gerer_equipe on membres_prestataire for all using (est_membre_prestataire(prestataire_id, true)) with check (est_membre_prestataire(prestataire_id, true));
create policy voir_acces on acces_prestataire for select using (a_role(hotel_id, 'administration') or est_membre_prestataire(prestataire_id));
create policy gerer_acces on acces_prestataire for update using (a_role(hotel_id, 'administration'));
create policy voir_invitations on invitations for select using (
  a_role(hotel_id, 'administration') or (prestataire_id is not null and est_membre_prestataire(prestataire_id)));
-- La création et l'acceptation des invitations passent par le serveur (connexion propriétaire),
-- qui vérifie le jeton, l'e-mail et l'expiration.

-- Configuration : rôle Intégration (le secret est chiffré par le serveur, jamais lisible ici)
create policy voir_connexions on pbx_connexions for select using (
  (hotel_id is not null and a_role(hotel_id, 'integration'))
  or (prestataire_id is not null and est_membre_prestataire(prestataire_id)));
create policy integ_services on services for all using (a_role(hotel_id, 'integration')) with check (a_role(hotel_id, 'integration'));
create policy lire_services on services for select using (a_role(hotel_id, 'consultation'));
create policy integ_numeros on numeros for all using (a_role(hotel_id, 'integration')) with check (a_role(hotel_id, 'integration'));
create policy integ_postes on postes for all using (a_role(hotel_id, 'integration')) with check (a_role(hotel_id, 'integration'));
create policy lire_postes on postes for select using (a_role(hotel_id, 'consultation'));

-- Données d'appels : rôle Consultation uniquement (le rôle Intégration seul ne voit rien)
create policy lire_appels on appels for select using (a_role(hotel_id, 'consultation'));
create policy lire_etapes on etapes for select using (
  exists (select 1 from appels a where a.id = appel_id and a_role(a.hotel_id, 'consultation')));
create policy lire_evenements on evenements for select using (
  exists (select 1 from etapes e join appels a on a.id = e.appel_id where e.id = etape_id and a_role(a.hotel_id, 'consultation')));
create policy lire_traitements on traitements_audio for select using (a_role(hotel_id, 'consultation'));
create policy lire_syntheses on syntheses for select using (a_role(hotel_id, 'consultation'));
create policy lire_catalogue on sujets_catalogue for select using (a_role(hotel_id, 'consultation'));
create policy lire_sujets on sujets for select using (
  exists (select 1 from appels a where a.id = appel_id and a_role(a.hotel_id, 'consultation')));
create policy lire_rapports on rapports for select using (a_role(hotel_id, 'consultation'));
create policy creer_rapports on rapports for insert with check (a_role(hotel_id, 'consultation') and auteur = utilisateur_courant());
create policy lire_collectes on collectes for select using (
  exists (select 1 from pbx_connexions c where c.id = connexion_id and
    ((c.hotel_id is not null and a_role(c.hotel_id, 'integration')) or (c.prestataire_id is not null and est_membre_prestataire(c.prestataire_id)))));

-- ---------------------------------------------------------------------------
-- 5. Tampon audio et rôle du site web
-- ---------------------------------------------------------------------------
-- Le tampon audio est un bucket Object Storage privé (tampon-audio), hors base :
-- seul le serveur y accède, chaque fichier est supprimé dès la synthèse enregistrée,
-- et une règle de cycle de vie purge tout fichier de plus de 24 h.

-- Rôle de connexion du site web, soumis à la RLS (mot de passe défini à part).
do $$ begin
  if not exists (select 1 from pg_roles where rolname = 'julie_web') then
    create role julie_web login;
  end if;
end $$;
grant usage on schema public to julie_web;
grant select, insert, update, delete on all tables in schema public to julie_web;
grant usage on all sequences in schema public to julie_web;
revoke all on jetons_connexion from julie_web;
grant execute on function a_role(uuid, text), est_membre_prestataire(uuid, boolean), utilisateur_courant() to julie_web;
