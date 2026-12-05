-- 0008 : notifications affichées sous la cloche, en haut à droite (l'e-mail reste en complément).
create table if not exists notifications (
  id bigserial primary key,
  utilisateur_id uuid not null references utilisateurs(id) on delete cascade,
  hotel_id uuid references hotels(id) on delete cascade,
  titre text not null,
  texte text,
  lien text,
  cle text,                       -- évite les doublons (ex. « quota 80 % de décembre » une seule fois)
  cree_le timestamptz not null default now(),
  lu_le timestamptz
);
create unique index if not exists notifications_cle on notifications (utilisateur_id, cle) where cle is not null;
create index if not exists notifications_non_lues on notifications (utilisateur_id, cree_le desc) where lu_le is null;
grant select, insert, update, delete on notifications to julie_web;
grant usage on all sequences in schema public to julie_web;
