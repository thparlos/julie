-- Horaires d'ouverture de chaque service (Réservations, Spa, Restaurant…), saisis par l'équipe.
-- {"1": [["09:00", "21:00"]], …, "7": []} ; null = horaires inconnus. Une demande de vente faite quand le service
-- concerné était fermé pèse plus lourd tant que l'hôtel n'a pas repris contact (app/suivi.py, moteur suivi-4).
alter table services add column if not exists horaires jsonb;
