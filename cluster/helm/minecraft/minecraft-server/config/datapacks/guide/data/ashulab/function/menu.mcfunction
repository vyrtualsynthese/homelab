scoreboard players set @s aide 0
tellraw @s [{"text":"Aide en jeu","color":"gold","bold":true}]
tellraw @s [{"text":"Choisissez une page :","color":"gray"}]
tellraw @s [{"text":"[Règles]","color":"aqua","clickEvent":{"action":"run_command","value":"/trigger aide set 2"},"hoverEvent":{"action":"show_text","contents":"Ouvrir cette page"}}]
tellraw @s [{"text":"[Les mondes]","color":"aqua","clickEvent":{"action":"run_command","value":"/trigger aide set 3"},"hoverEvent":{"action":"show_text","contents":"Ouvrir cette page"}}]
tellraw @s [{"text":"[Villes et parcelles]","color":"aqua","clickEvent":{"action":"run_command","value":"/trigger aide set 4"},"hoverEvent":{"action":"show_text","contents":"Ouvrir cette page"}}]
tellraw @s [{"text":"[Mort et tombe]","color":"aqua","clickEvent":{"action":"run_command","value":"/trigger aide set 5"},"hoverEvent":{"action":"show_text","contents":"Ouvrir cette page"}}]
tellraw @s [{"text":"[Boîte aux lettres]","color":"aqua","clickEvent":{"action":"run_command","value":"/trigger aide set 6"},"hoverEvent":{"action":"show_text","contents":"Ouvrir cette page"}}]
tellraw @s [{"text":"[Commandes utiles]","color":"aqua","clickEvent":{"action":"run_command","value":"/trigger aide set 7"},"hoverEvent":{"action":"show_text","contents":"Ouvrir cette page"}}]
