-- 0025 : alertes. CallPlot surveille les appels en continu et prévient (cloche, e-mail) quand quelque chose sort de
-- l'ordinaire par rapport aux 8 semaines précédentes, puis quand la situation revient à la normale.
-- Activées par défaut dès que le standard reçoit des appels : 4 alertes essentielles allumées, 2 proposées.
-- Lues et écrites seulement par julie_admin, après vérification des droits dans le code.

-- Ce qui est surveillé. type : standard_muet | decroche | perdus | rappels | sujet | attente | sur_mesure
create table if not exists alertes_regles (
  id           bigserial primary key,
  hotel_id     uuid not null references hotels(id) on delete cascade,
  type         text not null,
  actif        boolean not null default true,
  cibles       text[] not null default '{}',          -- téléphones ou groupes ; vide = tous
  sensibilite  text not null default 'normale' check (sensibilite in ('sensible', 'normale', 'gros_ecarts')),
  cloche       boolean not null default true,
  email        boolean not null default false,
  nom          text,                                   -- alertes sur mesure : la phrase de la personne
  regle        jsonb,                                  -- alertes sur mesure : {indicateur, comparaison, seuil, mot, fenetre}
  cree_par     uuid references utilisateurs(id) on delete set null,
  cree_le      timestamptz not null default now()
);
create unique index if not exists alertes_regles_type on alertes_regles (hotel_id, type) where type <> 'sur_mesure';

-- Qui les reçoit : un membre de l'équipe (utilisateur_id) ou une adresse extérieure (email).
create table if not exists alertes_destinataires (
  id              bigserial primary key,
  hotel_id        uuid not null references hotels(id) on delete cascade,
  utilisateur_id  uuid references utilisateurs(id) on delete cascade,
  email           text,
  cloche          boolean not null default true,
  par_email       boolean not null default false,
  cibles          text[] not null default '{}',       -- téléphones suivis ; vide = tous
  graves_seulement boolean not null default false,
  check ((utilisateur_id is null) <> (email is null))
);
create unique index if not exists alertes_dest_membre on alertes_destinataires (hotel_id, utilisateur_id) where utilisateur_id is not null;
create unique index if not exists alertes_dest_email on alertes_destinataires (hotel_id, lower(email)) where email is not null;

-- Réglages communs de l'organisation (créés à la première vérification).
create table if not exists alertes_reglages (
  hotel_id       uuid primary key references hotels(id) on delete cascade,
  nuit_calme     boolean not null default true,       -- pas d'e-mail entre 21 h et 7 h (envoyé au réveil)
  un_par_jour    boolean not null default true,       -- au plus un e-mail par alerte et par jour
  retour_normale boolean not null default true,       -- prévenir quand la situation revient à la normale
  initialise_le  timestamptz not null default now(),
  derniere_verif timestamptz
);

-- Chaque alerte détectée. statut : candidat (vue une fois, à confirmer) | ouvert | resolu
create table if not exists alertes_evenements (
  id            bigserial primary key,
  hotel_id      uuid not null references hotels(id) on delete cascade,
  regle_id      bigint references alertes_regles(id) on delete set null,
  type          text not null,
  telephone     text,                                  -- téléphone concerné ; vide = tout le standard
  statut        text not null default 'candidat' check (statut in ('candidat', 'ouvert', 'resolu')),
  grave         boolean not null default false,
  titre         text not null,
  texte         text,
  contenu       jsonb not null default '{}',           -- de quoi refaire le PDF de l'alerte
  vu_le         timestamptz not null default now(),    -- première détection
  ouverte_le    timestamptz,
  debut_local   timestamp,                             -- heure locale d'ouverture (comptes rendus)
  normal_depuis timestamptz,                           -- situation revenue à la normale, à confirmer
  resolue_le    timestamptz,
  emails_dus    boolean not null default false,        -- e-mail retenu pendant la nuit
  email_le      timestamptz,                           -- e-mails de l'alerte envoyés
  document_id   bigint references documents(id) on delete set null
);
create index if not exists alertes_evt_hotel on alertes_evenements (hotel_id, statut, vu_le desc);

alter table documents drop constraint if exists documents_genre_check;
alter table documents add constraint documents_genre_check check (genre in ('compte_rendu', 'document', 'alerte'));

do $$
declare t text;
begin
  foreach t in array array['alertes_regles', 'alertes_destinataires', 'alertes_reglages', 'alertes_evenements'] loop
    execute format('alter table %I enable row level security', t);
    execute format('revoke all on %I from julie_web', t);
  end loop;
end $$;
