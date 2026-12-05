-- 0005 : espace client CallPlot (organisation, essai gratuit, abonnement avec paiement simulé)
-- Les organisations existantes passent en formule Pro active : rien ne change pour elles.

alter table hotels add column if not exists type_activite text not null default 'hotellerie';
alter table hotels add column if not exists siret text;
alter table hotels add column if not exists adresse text;
alter table hotels add column if not exists abonnement text not null default 'actif';
alter table hotels add column if not exists essai_fin timestamptz;
alter table hotels add column if not exists formule text not null default 'pro';
alter table hotels add column if not exists depassement boolean not null default true;
alter table hotels add column if not exists plafond_euros int not null default 50;
alter table hotels add column if not exists abonne_le timestamptz;
alter table hotels add column if not exists termine_le timestamptz;

do $$ begin
  alter table hotels add constraint hotels_abonnement check (abonnement in ('essai', 'actif', 'termine'));
exception when duplicate_object then null; end $$;

-- Paiements simulés (en attendant le branchement du prestataire de paiement)
create table if not exists paiements_simules (
  id        bigserial primary key,
  hotel_id  uuid not null references hotels(id) on delete cascade,
  formule   text not null,
  montant   numeric(10, 2) not null,
  paye_par  uuid references utilisateurs(id),
  paye_le   timestamptz not null default now()
);
create index if not exists paiements_hotel on paiements_simules (hotel_id, paye_le desc);
