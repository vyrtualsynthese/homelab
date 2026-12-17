scoreboard players enable @a aide
execute as @a unless score @s guide_joined matches 1 run function ashulab:join
execute as @a[scores={aide=1}] run function ashulab:menu
execute as @a[scores={aide=2}] run function ashulab:page_premiers_pas
execute as @a[scores={aide=3}] run function ashulab:page_connexion
execute as @a[scores={aide=4}] run function ashulab:page_regles
execute as @a[scores={aide=5}] run function ashulab:page_mondes
execute as @a[scores={aide=6}] run function ashulab:page_claims
execute as @a[scores={aide=7}] run function ashulab:page_mort
execute as @a[scores={aide=8}] run function ashulab:page_ressources
execute as @a[scores={aide=9}] run function ashulab:page_commandes
