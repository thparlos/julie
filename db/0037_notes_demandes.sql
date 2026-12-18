-- Notes libres de l'équipe sur une demande (remplacent les boutons de réponse sur la fiche).
-- Lues seulement par le serveur, comme le reste du suivi des demandes.
create table if not exists notes_demandes (
  id          bigint generated always as identity primary key,
  demande_id  bigint not null references demandes(id) on delete cascade,
  auteur      uuid references utilisateurs(id) on delete set null,
  texte       text not null check (length(texte) between 1 and 2000),
  cree_le     timestamptz not null default now()
);
create index if not exists notes_demandes_demande on notes_demandes (demande_id, cree_le);
alter table notes_demandes enable row level security;
revoke all on notes_demandes from julie_web;
