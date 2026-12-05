-- 0017 : back office CallPlot. Suspension manuelle d'une organisation, et journal des actions d'administration.
alter table hotels add column if not exists suspendu_le timestamptz;
alter table hotels add column if not exists suspendu_motif text;

create table if not exists journal_admin (
  id          bigserial primary key,
  le          timestamptz not null default now(),
  par         uuid references utilisateurs(id) on delete set null,
  par_email   text not null,
  action      text not null,
  cible       text not null,          -- 'organisation', 'utilisateur'…
  cible_id    text not null,
  cible_nom   text,
  details     jsonb not null default '{}'
);
create index if not exists journal_admin_le on journal_admin (le desc);
create index if not exists journal_admin_cible on journal_admin (cible, cible_id, le desc);
revoke all on journal_admin from julie_web;
