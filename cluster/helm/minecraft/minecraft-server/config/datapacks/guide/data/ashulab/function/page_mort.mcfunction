scoreboard players set @s aide 0
tellraw @s [{"text":"Mort et tombe","color":"gold","bold":true}]
tellraw @s [{"text":"Lobby : vous réapparaissez sans rien perdre.","color":"white"}]
tellraw @s [{"text":"Ferme : tout l'inventaire reste dans une tombe privée.","color":"white"}]
tellraw @s [{"text":"Une tombe n'expire pas et seul son propriétaire peut l'ouvrir.","color":"white"}]
tellraw @s [{"text":"La moitié de l'expérience est perdue ; la tombe rend l'autre moitié.","color":"white"}]
tellraw @s [{"text":"Après une mort en ferme, revenez chercher votre tombe.","color":"white"}]
tellraw @s [{"text":"[Retour au menu]","color":"aqua","click_event":{"action":"run_command","command":"/trigger aide set 1"},"hover_event":{"action":"show_text","value":"Revenir au menu principal"}}]
