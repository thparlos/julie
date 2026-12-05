-- 0006 : changement de standard. L'ancienne connexion est archivée (plus collectée, clés effacées),
-- son historique d'appels reste rattaché à l'organisation ; la nouvelle connexion repart de zéro.
alter table pbx_connexions add column if not exists archive_le timestamptz;

-- Nom parlant d'un téléphone, choisi par le client ou le prestataire (le nom Yeastar reste à côté)
alter table postes add column if not exists libelle text;
