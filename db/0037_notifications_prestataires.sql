-- 0037 : e-mails de notification des prestataires (alertes, comptes rendus, surveillance, fin d'import…).
-- Coupés par défaut pendant le prototypage ; on les rallume prestataire par prestataire dans le back office.
-- Les e-mails qui répondent à une action de la personne (codes, mot de passe, invitations, support) partent toujours.
alter table prestataires add column if not exists notifications_email boolean not null default false;
