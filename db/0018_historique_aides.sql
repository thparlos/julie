-- 0018 : import de l'historique des appels au choix (30 jours à 12 mois), en arrière-plan et par lots,
-- et suivi des alertes « enregistrements non transmis ».
create table if not exists imports_historique (
  id           bigserial primary key,
  hotel_id     uuid not null references hotels(id) on delete cascade,
  connexion_id bigint not null references pbx_connexions(id) on delete cascade,
  jours        int not null check (jours between 1 and 400),
  demande_par  uuid references utilisateurs(id) on delete set null,
  demande_le   timestamptz not null default now(),
  page         int not null default 1,          -- prochaine page du journal Yeastar à lire
  vus          int not null default 0,
  importes     int not null default 0,
  plus_ancien  text,                            -- uid le plus ancien atteint (date de l'appel)
  termine_le   timestamptz,
  erreur       text,
  maj_le       timestamptz not null default now()
);
create index if not exists imports_historique_en_cours on imports_historique (demande_le) where termine_le is null;
grant select on imports_historique to julie_web;
