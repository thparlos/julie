-- 0011 : dernière erreur d'un envoi programmé, affichée dans l'historique des comptes rendus.
alter table comptes_rendus_programmes add column if not exists derniere_erreur text;
