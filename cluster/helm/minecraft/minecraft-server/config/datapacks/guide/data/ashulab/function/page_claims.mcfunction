scoreboard players set @s aide 0
tellraw @s [{"text":"Villes et parcelles","color":"gold","bold":true}]
tellraw @s [{"text":"Chaque joueur peut fonder sa propre ville ; rejoindre une ville est volontaire.","color":"white"}]
tellraw @s [{"text":"Les parcelles protègent les constructions et les coffres.","color":"white"}]
tellraw @s [{"text":"Le maire gère les parcelles de la ville, pas celles des habitants.","color":"white"}]
tellraw @s [{"text":"Quitter une ville remet ses parcelles à la ville ; réfléchissez avant.","color":"white"}]
tellraw @s [{"text":"Dans la ferme, le propriétaire peut activer le PvP sur sa parcelle.","color":"white"}]
tellraw @s [{"text":"[Retour au menu]","color":"aqua","click_event":{"action":"run_command","command":"/trigger aide set 1"},"hover_event":{"action":"show_text","value":"Revenir au menu principal"}}]
