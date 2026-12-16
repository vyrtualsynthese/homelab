scoreboard players set @s aide 0
tellraw @s [{"text":"Boîte aux lettres","color":"gold","bold":true}]
tellraw @s [{"text":"Dans la ferme : /mb send package envoie un colis à vous-même.","color":"white"}]
tellraw @s [{"text":"Dans un lobby : /mb open ouvre votre boîte aux lettres.","color":"white"}]
tellraw @s [{"text":"Le lobby ne peut pas envoyer de colis ; la ferme ne peut pas ouvrir.","color":"white"}]
tellraw @s [{"text":"Les boîtes aux lettres physiques sont réservées aux mondes lobby.","color":"white"}]
tellraw @s [{"text":"Les minerais et les structures utiles sont dans la ferme.","color":"white"}]
tellraw @s [{"text":"[Retour au menu]","color":"aqua","clickEvent":{"action":"run_command","value":"/trigger aide set 1"},"hoverEvent":{"action":"show_text","contents":"Revenir au menu principal"}}]
