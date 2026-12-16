scoreboard players set @s aide 0
tellraw @s [{"text":"Les mondes","color":"gold","bold":true}]
tellraw @s [{"text":"Amis : monde privé du groupe des amis.","color":"white"}]
tellraw @s [{"text":"Communauté : monde lobby permanent, ouvert plus tard au public.","color":"white"}]
tellraw @s [{"text":"VIP : monde lobby réservé aux abonnés et VIP.","color":"white"}]
tellraw @s [{"text":"Ferme : monde saisonnier pour les ressources, remis à zéro.","color":"white"}]
tellraw @s [{"text":"Chaque monde a son propre Nether et son propre End.","color":"white"}]
tellraw @s [{"text":"[Retour au menu]","color":"aqua","clickEvent":{"action":"run_command","value":"/trigger aide set 1"},"hoverEvent":{"action":"show_text","contents":"Revenir au menu principal"}}]
