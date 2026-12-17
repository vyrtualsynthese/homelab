scoreboard players set @s aide 0
tellraw @s [{"text":"Règles","color":"gold","bold":true}]
tellraw @s [{"text":"Lobby : PvP interdit et inventaire conservé à la mort.","color":"white"}]
tellraw @s [{"text":"Ferme : PvP dans la nature ; les parcelles sont protégées.","color":"white"}]
tellraw @s [{"text":"Construisez uniquement dans les parcelles de votre ville.","color":"white"}]
tellraw @s [{"text":"Le portail du Nether et de l'End reste dans son propre monde.","color":"white"}]
tellraw @s [{"text":"Ni économie, ni impôts, ni guerre ; les réclamations ne peuvent pas être prises par un autre joueur.","color":"white"}]
tellraw @s [{"text":"Ne partagez pas votre compte : chaque joueur se connecte avec le sien.","color":"white"}]
tellraw @s [{"text":"[Retour au menu]","color":"aqua","click_event":{"action":"run_command","command":"/trigger aide set 1"},"hover_event":{"action":"show_text","value":"Revenir au menu principal"}}]
