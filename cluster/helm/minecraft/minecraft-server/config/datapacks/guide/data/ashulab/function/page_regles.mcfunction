scoreboard players set @s aide 0
tellraw @s [{"text":"Règles","color":"gold","bold":true}]
tellraw @s [{"text":"Lobby : PvP interdit et inventaire conservé à la mort.","color":"white"}]
tellraw @s [{"text":"Ferme : PvP dans la nature ; les parcelles sont protégées.","color":"white"}]
tellraw @s [{"text":"Construisez uniquement dans les parcelles de votre ville.","color":"white"}]
tellraw @s [{"text":"Le portail du Nether et de l'End reste dans son propre monde.","color":"white"}]
tellraw @s [{"text":"[Retour au menu]","color":"aqua","clickEvent":{"action":"run_command","value":"/trigger aide set 1"},"hoverEvent":{"action":"show_text","contents":"Revenir au menu principal"}}]
