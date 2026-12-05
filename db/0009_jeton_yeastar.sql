-- 0009 : le jeton Yeastar est gardé (chiffré) pour être réutilisé après un redémarrage du serveur.
-- Yeastar n'accepte que 8 jetons valables à la fois par application API : en redemander un à chaque
-- redémarrage, test ou vérification finissait par bloquer la connexion (codes 60002 et -1).
alter table pbx_connexions add column if not exists jeton_chiffre bytea;
alter table pbx_connexions add column if not exists jeton_expire timestamptz;
