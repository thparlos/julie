-- 0003 : réglages du tableau de bord et cache des indicateurs (recalculés toutes les 10 minutes)
alter table hotels add column if not exists objectif_decroche int not null default 90
  check (objectif_decroche between 1 and 100);
alter table hotels add column if not exists jour_debut int not null default 7 check (jour_debut between 0 and 23);
alter table hotels add column if not exists jour_fin int not null default 22 check (jour_fin between 1 and 24);
alter table services add column if not exists objectif_decroche int check (objectif_decroche between 1 and 100);

-- origine_empreinte = empreinte du correspondant externe (l'appelant d'un appel entrant,
-- l'appelé d'un appel sortant). Les numéros externes ne sont jamais gardés en clair.
update appels set destination = null where type = 'Outbound';

create table if not exists stats_cache (
  hotel_id    uuid not null references hotels(id) on delete cascade,
  cle         text not null,
  valeur      jsonb not null,
  calcule_le  timestamptz not null default now(),
  primary key (hotel_id, cle)
);
alter table stats_cache enable row level security;
drop policy if exists lire_stats on stats_cache;
create policy lire_stats on stats_cache for select using (a_role(hotel_id, 'consultation'));
grant select on stats_cache to julie_web;
