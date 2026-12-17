-- 0027 : journal par personne.
-- 1. Les menus vocaux ne comptent plus comme « décroché » : c'est une voix automatique qui répond, pas une personne.
update etapes e set decroche_humain = false
  from postes p where e.poste_id = p.id and p.genre = 'menu' and e.decroche_humain;

-- 2. Un appel interne (entre deux postes de l'organisation) n'a pas de client : l'empreinte enregistrée était celle
--    du poste appelant, ce qui créait de faux « clients » qui appellent des centaines de fois.
update appels set origine_empreinte = null where type = 'Internal' and origine_empreinte is not null;
delete from stats_cache;

-- 3. Numéro des personnes à rappeler, sur choix de l'organisation (désactivé par défaut).
--    Gardé chiffré, seulement pour les appels à rappeler, 30 jours au plus après l'appel ; les appels décrochés
--    attendent leur synthèse 48 h au plus, puis leur numéro est effacé s'il n'y a pas de rappel à faire.
alter table hotels add column if not exists numeros_a_rappeler boolean not null default false;
create table if not exists numeros_rappel (
  appel_id        bigint primary key references appels(id) on delete cascade,
  hotel_id        uuid not null references hotels(id) on delete cascade,
  numero_chiffre  bytea not null,
  expire_le       timestamptz not null
);
create index if not exists numeros_rappel_expire on numeros_rappel (expire_le);
create index if not exists numeros_rappel_hotel on numeros_rappel (hotel_id);
alter table numeros_rappel enable row level security;     -- aucune politique : lu seulement par le serveur
revoke all on numeros_rappel from julie_web;
