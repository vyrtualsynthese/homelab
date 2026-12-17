scoreboard players set @s aide 0
tellraw @s [{"text":"Les mondes","color":"gold","bold":true}]
tellraw @s [{"text":"Amis : monde privé du groupe des amis.","color":"white"}]
tellraw @s [{"text":"Communauté : monde lobby permanent, ouvert plus tard au public.","color":"white"}]
tellraw @s [{"text":"VIP : monde lobby réservé aux abonnés et VIP.","color":"white"}]
tellraw @s [{"text":"Ferme : monde saisonnier pour les ressources, remis à zéro.","color":"white"}]
tellraw @s [{"text":"Chaque monde a son propre Nether et son propre End.","color":"white"}]
tellraw @s [{"text":"[Retour au menu]","color":"aqua","click_event":{"action":"run_command","command":"/trigger aide set 1"},"hover_event":{"action":"show_text","value":"Revenir au menu principal"}}]
