-- 0010 : comptes rendus automatiques (programmés ou ponctuels) et documents générés.
create table if not exists comptes_rendus_programmes (
  id bigserial primary key,
  hotel_id uuid not null references hotels(id) on delete cascade,
  nom text not null,
  frequence text not null check (frequence in ('hebdo', 'mensuel')),
  destinataires text[] not null,
  actif boolean not null default true,
  cree_par uuid references utilisateurs(id) on delete set null,
  cree_le timestamptz not null default now(),
  dernier_envoi timestamptz,
  prochain timestamptz not null
);
create index if not exists crp_prochain on comptes_rendus_programmes (prochain) where actif;

-- Documents générés : comptes rendus (genre 'compte_rendu') et, plus tard, rapports d'analyse ('document').
-- Le contenu est gardé en JSON : le PDF est refait à la demande, rien n'est stocké en fichier.
create table if not exists documents (
  id bigserial primary key,
  hotel_id uuid not null references hotels(id) on delete cascade,
  genre text not null check (genre in ('compte_rendu', 'document')),
  titre text not null,
  debut timestamp,
  fin timestamp,
  contenu jsonb not null,
  programme_id bigint references comptes_rendus_programmes(id) on delete set null,
  cree_par uuid references utilisateurs(id) on delete set null,
  cree_le timestamptz not null default now(),
  envois jsonb not null default '[]'
);
create index if not exists documents_hotel on documents (hotel_id, genre, cree_le desc);
grant select, insert, update, delete on comptes_rendus_programmes, documents to julie_web;
grant usage on all sequences in schema public to julie_web;
