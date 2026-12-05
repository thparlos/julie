-- 0014 : espace prestataire. Une invitation peut être annulée par celui qui l'a envoyée, ou devenir inutile
-- (le client a connecté son standard lui-même avant que le prestataire ouvre le lien). Le lien reste
-- utilisable : le prestataire peut encore accepter l'accès pour aider à nommer les téléphones.
alter table invitations add column if not exists annule_le timestamptz;
alter table invitations add column if not exists inutile_le timestamptz;
-- Fin d'accès d'un prestataire : qui l'a retiré et quand (le prestataire lui-même ou le client).
alter table acces_prestataire add column if not exists retire_le timestamptz;
alter table acces_prestataire add column if not exists retire_par uuid references utilisateurs(id) on delete set null;
-- Systèmes téléphoniques à venir (3CX, Webex, Teams Phone…) : « Être prévenu » garde l'intérêt de l'organisation.
create table if not exists interets_integration (
  hotel_id    uuid not null references hotels(id) on delete cascade,
  systeme     text not null,
  demande_par uuid references utilisateurs(id) on delete set null,
  demande_le  timestamptz not null default now(),
  primary key (hotel_id, systeme)
);
grant select, insert, update, delete on interets_integration to julie_web;
