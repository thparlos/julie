-- Jauge de la recherche d'enregistrements : appels décrochés de la période et combien ont un enregistrement.
alter table recherches_enregistrements add column if not exists decroches int;
alter table recherches_enregistrements add column if not exists trouves int;
alter table recherches_enregistrements add column if not exists deja int;
