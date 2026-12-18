-- Numéros fréquents classés par l'équipe : un numéro qui n'est pas un client (téléphones des chambres derrière une
-- passerelle, équipe, partenaire, relais qui masque le vrai client) ne crée jamais de fiche ni de « client qui
-- rappelle ». « client » est aussi gardé : le numéro a été vu et confirmé, il n'est plus signalé.
create table if not exists correspondants (
  hotel_id    uuid not null references hotels(id) on delete cascade,
  empreinte   text not null,
  categorie   text not null check (categorie in ('client', 'chambres', 'equipe', 'partenaire', 'relais')),
  note        text,
  classe_par  uuid references utilisateurs(id) on delete set null,
  classe_le   timestamptz not null default now(),
  primary key (hotel_id, empreinte)
);
alter table correspondants enable row level security;
revoke all on correspondants from julie_web;

-- Catégorie recopiée sur chaque appel (null = client) : les écrans et statistiques filtrent sans jointure.
alter table appels add column if not exists categorie text
  check (categorie in ('chambres', 'equipe', 'partenaire', 'relais'));
create index if not exists appels_categorie on appels (hotel_id, origine_empreinte) where categorie is not null;

-- Numéro de chambre cité dans un appel des chambres : gardé à part, jamais dans les textes, effacé après 30 jours.
alter table syntheses add column if not exists chambre text;
alter table syntheses add column if not exists chambre_expire_le timestamptz;

-- Ce qui reste à vendre (extraction) : séjour déjà réservé ? et quoi.
alter table demandes_extraites add column if not exists sejour_reserve text check (sejour_reserve in ('oui', 'non'));
alter table demandes_extraites add column if not exists a_vendre text
  check (a_vendre in ('hebergement', 'seminaire', 'groupe', 'evenement', 'restaurant', 'spa', 'autre', 'rien'));
alter table demandes add column if not exists sejour_reserve text check (sejour_reserve in ('oui', 'non'));
alter table demandes add column if not exists a_vendre text
  check (a_vendre in ('hebergement', 'seminaire', 'groupe', 'evenement', 'restaurant', 'spa', 'autre', 'rien'));
