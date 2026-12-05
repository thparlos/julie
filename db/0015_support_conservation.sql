-- 0015 : demandes de support suivies, et suppression des données 90 jours après la fin d'un abonnement.

create table if not exists demandes_support (
  id          bigserial primary key,
  auteur      uuid references utilisateurs(id) on delete set null,
  email       text not null,
  hotel_id    uuid references hotels(id) on delete set null,
  categorie   text not null default 'question',
  objet       text not null,
  description text not null,
  statut      text not null default 'en_attente' check (statut in ('en_attente', 'en_cours', 'resolue')),
  echanges    jsonb not null default '[]',      -- [{de: 'client' | 'support', par, texte, le}]
  cree_le     timestamptz not null default now(),
  maj_le      timestamptz not null default now()
);
create index if not exists demandes_auteur on demandes_support (auteur, maj_le desc);
create index if not exists demandes_statut on demandes_support (statut, maj_le desc);
grant select, insert, update on demandes_support to julie_web;
grant usage on all sequences in schema public to julie_web;

-- Conservation : rappels envoyés à J-30 et J-7, puis suppression des données (la ligne de l'organisation et ses
-- factures sont gardées). Chaque suppression, réelle ou simulée, est journalisée.
alter table hotels add column if not exists rappel_j30_le timestamptz;
alter table hotels add column if not exists rappel_j7_le timestamptz;
alter table hotels add column if not exists donnees_supprimees_le timestamptz;
create table if not exists suppressions_donnees (
  id          bigserial primary key,
  hotel_id    uuid references hotels(id) on delete set null,
  organisation text not null,
  fin_abonnement timestamptz,
  le          timestamptz not null default now(),
  simulation  boolean not null default false,
  details     jsonb not null default '{}'
);
