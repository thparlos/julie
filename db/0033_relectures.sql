-- 0033 : relecture d'un échantillon d'appels sans fiche (spécification « Demandes à suivre », monitoring).
-- Chaque jour, quelques conversations analysées qui n'ont ouvert aucune demande sont tirées au hasard ; l'équipe lit
-- la synthèse et répond « y avait-il une action à faire ? ». Chaque « oui » est un oubli compté.
-- Lue et écrite seulement par julie_admin.
create table if not exists relectures (
  appel_id        bigint primary key references appels(id) on delete cascade,
  hotel_id        uuid not null references hotels(id) on delete cascade,
  action_a_faire  boolean not null,
  utilisateur_id  uuid,
  commentaire     text,
  relu_le         timestamptz not null default now()
);
create index if not exists relectures_hotel on relectures (hotel_id, relu_le);
alter table relectures enable row level security;          -- aucune politique : lu seulement par le serveur
revoke all on relectures from julie_web;
