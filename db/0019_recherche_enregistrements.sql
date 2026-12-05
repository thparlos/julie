-- 0019 : recherche des enregistrements disponibles sur le standard avant d'analyser des appels passés.
create table if not exists recherches_enregistrements (
  id         bigserial primary key,
  hotel_id   uuid not null references hotels(id) on delete cascade,
  jours      int not null,
  appels     bigint[] not null default '{}',     -- appels de l'organisation avec un enregistrement, pas encore analysés
  fichiers   int not null default 0,
  secondes   int not null default 0,
  hors_historique int not null default 0,        -- enregistrements d'appels absents de CallPlot (standard propre)
  limite     boolean not null default false,     -- recherche arrêtée avant la fin de la période
  cree_par   uuid references utilisateurs(id) on delete set null,
  cree_le    timestamptz not null default now(),
  lance_le   timestamptz
);
revoke all on recherches_enregistrements from julie_web;
