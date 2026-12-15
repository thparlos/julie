-- 0024 : synthèses enrichies. En plus du résumé et de l'issue : le ressenti du client, ce qu'il reste à faire
-- (rappeler le client, par quel service) et le lien avec ses appels précédents (même empreinte de numéro, sur
-- 90 jours au plus). Les synthèses déjà faites gardent ces champs vides.
alter table syntheses add column if not exists ressenti text;           -- Satisfait | Neutre | Impatient | Mécontent
alter table syntheses add column if not exists a_rappeler boolean;
alter table syntheses add column if not exists suivi text;              -- ce qu'il reste à faire, anonymisé
alter table syntheses add column if not exists suivi_service text;
alter table syntheses add column if not exists contexte text;           -- lien avec les appels précédents, anonymisé
create index if not exists appels_empreinte on appels (hotel_id, origine_empreinte, debut);
