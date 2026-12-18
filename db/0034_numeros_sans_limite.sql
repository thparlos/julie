-- 0034 : option de prototype « garder les numéros sans limite de durée ».
-- Ne s'applique qu'avec le réglage « Tous les appels avec l'extérieur » : les numéros sont gardés chiffrés, comme
-- avant, mais sans la limite de 30 jours (expire_le = 'infinity'). À désactiver après le prototype : décocher l'option
-- ramène chaque numéro gardé à 30 jours après son appel, et le passage horaire efface ceux qui ont dépassé.
alter table hotels add column if not exists numeros_sans_limite boolean not null default false;
