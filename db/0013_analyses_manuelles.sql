-- 0013 : analyses à la demande (« Nouvelle analyse »). Une analyse est un document de genre 'document' dont le
-- contenu garde la conversation (question, précisions, réponses). maj_le : dernière réponse, pour l'historique.
alter table documents add column if not exists maj_le timestamptz not null default now();
create index if not exists documents_maj on documents (hotel_id, genre, maj_le desc);
