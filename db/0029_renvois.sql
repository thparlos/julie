-- 0029 : appel entrant qui présente un numéro de l'organisation comme appelant (renvoi par un service extérieur,
-- par exemple un accueil automatique qui transfère vers l'hôtel avec le numéro principal de l'hôtel).
-- Ce n'est pas un client : pas d'empreinte, pas de fiche, pas de « client qui rappelle ».
-- Les appels déjà importés sont repérés par la collecte (collecte.marquer_renvois), qui connaît la clé des empreintes.
alter table appels add column if not exists renvoye boolean not null default false;
