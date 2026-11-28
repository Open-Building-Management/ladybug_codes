# modification de fichiers idf avec notepad++

## supprimer toutes les occurences de {...}

Ctrl + H (Remplacer).
Dans « Mode de recherche », choisir Expression régulière.
Dans « Rechercher » :
```
\{[^}]*\}
```
Champ « Remplacer par » complètement vide

## supprimer tous les trailing whitespaces

```
[ \t]+$
```
