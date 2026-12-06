-- 0021 : collecte complète du standard Yeastar pour les bilans d'appels.
--  - files d'attente, groupes d'appel et menus vocaux suivis comme des « téléphones » (même table que les postes),
--    avec leurs membres et les numéros entrants qui y arrivent ;
--  - un poste peut être exclu de l'import (poste de test) tout en restant dans la liste ;
--  - routes entrantes (numéro composé → destination), rapports Yeastar des files d'attente et du menu vocal ;
--  - événements des étapes d'appel (transferts…), temps passé dans le menu vocal, qui a raccroché ;
--  - calendrier des vacances scolaires et des jours fériés, zone choisie par organisation.

alter table postes add column if not exists genre text not null default 'poste';
do $$ begin
  alter table postes add constraint postes_genre check (genre in ('poste', 'file', 'groupe', 'menu'));
exception when duplicate_object then null; end $$;
alter table postes add column if not exists exclu boolean not null default false;
alter table postes add column if not exists membres text[] not null default '{}';       -- files et groupes : postes membres
alter table postes add column if not exists touches jsonb;                               -- menus vocaux : touche → destination
alter table postes add column if not exists numeros_entrants text[] not null default '{}';  -- numéros qui arrivent ici
alter table postes add column if not exists yeastar_id int;

-- Import de l'historique jusqu'à 24 mois (730 jours)
alter table imports_historique drop constraint if exists imports_historique_jours_check;
alter table imports_historique add constraint imports_historique_jours_check check (jours between 1 and 800);

alter table appels add column if not exists menu_s int;            -- temps passé dans le menu vocal
alter table appels add column if not exists raccroche_par text;    -- Extension | External | System

alter table hotels add column if not exists zone_vacances text not null default 'toutes';
do $$ begin
  alter table hotels add constraint hotels_zone_vacances check (zone_vacances in ('toutes', 'A', 'B', 'C', 'Corse', 'aucune'));
exception when duplicate_object then null; end $$;

alter table pbx_connexions add column if not exists config_maj_le timestamptz;
alter table pbx_connexions add column if not exists config_erreur text;
alter table pbx_connexions add column if not exists rapports_format text;     -- format de date accepté par call_report
alter table pbx_connexions add column if not exists rapports_erreur text;
alter table pbx_connexions add column if not exists rapports_maj_le timestamptz;

-- Routes entrantes du standard : quel numéro composé arrive où, selon les horaires.
create table if not exists routes_entrantes (
  id           bigint generated always as identity primary key,
  connexion_id bigint not null references pbx_connexions(id) on delete cascade,
  yeastar_id   int not null,
  nom          text,
  numeros      text[] not null default '{}',     -- numéros ou motifs Yeastar (_X., [2-5]…)
  destination  jsonb,                            -- {genre, numero, libelle} en heures d'ouverture (ou toujours)
  hors_heures  jsonb,
  feries       jsonb,
  maj_le       timestamptz not null default now(),
  unique (connexion_id, yeastar_id)
);

-- Rapport Yeastar « performance des files d'attente » : un passage d'appel dans une file.
create table if not exists passages_files (
  id           bigint generated always as identity primary key,
  hotel_id     uuid not null references hotels(id) on delete cascade,
  connexion_id bigint not null references pbx_connexions(id) on delete cascade,
  cle          text not null,
  file_numero  text not null,
  agent_numero text,
  debut        timestamp,
  origine_empreinte text,
  statut       text,             -- answered | abandoned | missed
  attente_s    int,              -- sonnerie dans la file avant décroché ou abandon
  conversation_s int,
  maintien_s   int,
  resultat     text,
  appel_id     bigint references appels(id) on delete set null,
  unique (connexion_id, cle)
);
create index if not exists passages_files_hotel on passages_files (hotel_id, debut);

-- Rapport Yeastar du menu vocal : la touche pressée par l'appelant.
create table if not exists choix_menus (
  id           bigint generated always as identity primary key,
  hotel_id     uuid not null references hotels(id) on delete cascade,
  connexion_id bigint not null references pbx_connexions(id) on delete cascade,
  cle          text not null,
  menu_numero  text not null,
  debut        timestamp,
  origine_empreinte text,
  touche       text,
  destination  text,
  destination_genre text,
  duree_s      int,
  appel_id     bigint references appels(id) on delete set null,
  unique (connexion_id, cle)
);
create index if not exists choix_menus_hotel on choix_menus (hotel_id, debut);

-- Jours de rapport déjà lus (un rapport Yeastar = un objet × un jour).
create table if not exists rapports_jours (
  connexion_id bigint not null references pbx_connexions(id) on delete cascade,
  genre        text not null,
  objet        text not null,
  jour         date not null,
  lignes       int not null default 0,
  erreur       text,
  maj_le       timestamptz not null default now(),
  primary key (connexion_id, genre, objet, jour)
);

-- Calendriers publics (education.gouv.fr, api.gouv.fr) : un jour de vacances = [debut, fin[.
create table if not exists vacances_scolaires (
  zone         text not null,         -- A, B, C, Corse
  description  text not null,
  annee_scolaire text,
  debut        date not null,
  fin          date not null,
  primary key (zone, description, debut)
);
create table if not exists jours_feries (
  jour         date primary key,
  nom          text not null
);
create table if not exists calendriers (
  nom          text primary key,
  maj_le       timestamptz,
  erreur       text
);

do $$
declare t text;
begin
  foreach t in array array['routes_entrantes', 'passages_files', 'choix_menus', 'rapports_jours',
                           'vacances_scolaires', 'jours_feries', 'calendriers'] loop
    execute format('alter table %I enable row level security', t);
    execute format('revoke all on %I from julie_web', t);
  end loop;
end $$;
