-- 0006 : changement de standard. L'ancienne connexion est archivée (plus collectée, clés effacées),
-- son historique d'appels reste rattaché à l'organisation ; la nouvelle connexion repart de zéro.
alter table pbx_connexions add column if not exists archive_le timestamptz;
