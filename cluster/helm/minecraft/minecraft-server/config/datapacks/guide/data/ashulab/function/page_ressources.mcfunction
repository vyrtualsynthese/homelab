scoreboard players set @s aide 0
tellraw @s [{"text":"Boîte aux lettres","color":"gold","bold":true}]
tellraw @s [{"text":"Dans la ferme : /mb send package envoie un colis à vous-même.","color":"white","click_event":{"action":"suggest_command","command":"/mb send package"},"hover_event":{"action":"show_text","value":"Remplir la commande"}}]
tellraw @s [{"text":"Dans un lobby : /mb open ouvre votre boîte aux lettres.","color":"white","click_event":{"action":"suggest_command","command":"/mb open"},"hover_event":{"action":"show_text","value":"Remplir la commande"}}]
tellraw @s [{"text":"Le lobby ne peut pas envoyer de colis ; la ferme ne peut pas ouvrir.","color":"white"}]
tellraw @s [{"text":"Les boîtes aux lettres physiques sont réservées aux mondes lobby.","color":"white"}]
tellraw @s [{"text":"Les minerais et les structures utiles sont dans la ferme.","color":"white"}]
tellraw @s [{"text":"[Retour au menu]","color":"aqua","click_event":{"action":"run_command","command":"/trigger aide set 1"},"hover_event":{"action":"show_text","value":"Revenir au menu principal"}}]
