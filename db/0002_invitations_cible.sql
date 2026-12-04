-- 0002 : une invitation vise soit une personne (membre de l'hôtel), soit une entreprise prestataire.
alter table invitations add column if not exists cible text not null default 'personne'
  check (cible in ('personne', 'prestataire'));
-- Refus explicite d'une demande
alter table invitations add column if not exists refuse_le timestamptz;
