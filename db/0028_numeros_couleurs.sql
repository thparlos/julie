-- 0028 : numéros affichés au choix de l'organisation.
--   aucun  : rien n'est gardé (par défaut) ;
--   rappel : seulement les personnes à rappeler (comportement de 0027) ;
--   tous   : le numéro de chaque appel avec l'extérieur, entrant ou sortant, 30 jours au plus.
-- Les appels internes n'ont jamais de numéro gardé.
alter table hotels add column if not exists numeros_mode text not null default 'aucun';
alter table hotels drop constraint if exists hotels_numeros_mode_check;
alter table hotels add constraint hotels_numeros_mode_check check (numeros_mode in ('aucun', 'rappel', 'tous'));
update hotels set numeros_mode = 'rappel' where numeros_a_rappeler and numeros_mode = 'aucun';

-- Numéro extérieur d'une étape (transfert ou renvoi vers un numéro qui n'est pas un poste : un spa, un
-- prestataire, un portable…), pour que l'organisation voie où partent ses appels et corrige son standard.
-- Mêmes règles que les numéros des correspondants : chiffré, si l'organisation affiche des numéros, 30 jours au plus.
create table if not exists numeros_etapes (
  etape_id        bigint primary key references etapes(id) on delete cascade,
  hotel_id        uuid not null references hotels(id) on delete cascade,
  numero_chiffre  bytea not null,
  expire_le       timestamptz not null
);
create index if not exists numeros_etapes_expire on numeros_etapes (expire_le);
create index if not exists numeros_etapes_hotel on numeros_etapes (hotel_id);
alter table numeros_etapes enable row level security;     -- aucune politique : lu seulement par le serveur
revoke all on numeros_etapes from julie_web;
