-- Relais (ex. l'IA standardiste qui transfère avec le numéro de l'hôtel) : les lignes de l'hôtel par lesquelles
-- arrivent les clients déjà sur place (ex. la file « IA Chambre »). Un appel du relais arrivé par l'une d'elles est
-- traité comme un appel des chambres. 9 derniers chiffres du numéro, pour ignorer +33 / 0.
alter table correspondants add column if not exists lignes_sur_place text[] not null default '{}';
