-- 0022 : analyses demandées par e-mail (rapport@callplot.io).
-- Chaque e-mail relevé dans la boîte est noté une seule fois (empreinte du Message-ID) avec ce qui en a été fait :
-- analyse envoyée, refus (signature absente, adresse inconnue, aucune organisation…) ou ignoré (réponse automatique).
-- Sert aussi à limiter le nombre de demandes par personne et par jour.

create table if not exists demandes_email (
  id            bigserial primary key,
  empreinte     text not null unique,              -- sha256 du Message-ID (ou du message brut s'il n'en a pas)
  recu_le       timestamptz not null default now(),
  expediteur    text not null,                     -- adresse « From », en minuscules
  sujet         text,
  verification  text,                              -- ex. « dkim:gmail.com » ou la raison du refus
  user_id       uuid references utilisateurs(id) on delete set null,
  hotel_id      uuid references hotels(id) on delete set null,
  document_id   bigint references documents(id) on delete set null,
  destinataires text[] not null default '{}',      -- adresses qui ont reçu le PDF
  ecartes       text[] not null default '{}',      -- adresses en copie qui ne l'ont pas reçu
  statut        text not null check (statut in ('envoye', 'refuse', 'ignore', 'erreur')),
  motif         text
);
create index if not exists demandes_email_expediteur on demandes_email (expediteur, recu_le desc);
alter table demandes_email enable row level security;   -- lu seulement par julie_admin (back office)
revoke all on demandes_email from julie_web;
