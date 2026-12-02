# Lokaler API-Vertrag (v0)

Loopback HTTP, Authorization: Bearer <Token>. Token wird einer Identität aus der Serverkonfiguration zugeordnet. Alle Identitäten sind Mitglieder desselben Demo-Haushalts; keine privaten Bereiche. Keine Token in URLs, Logs oder Datenbank.

| Methode | Pfad | Wirkung |
| --- | --- | --- |
| GET | /api/items | Gemeinsame Einträge lesen |
| POST | /api/items | Eintrag anlegen |
| POST | /api/items/{id}/completion | Aufgabe/Einkauf erledigen oder zurücksetzen |

JSON bei Schreibzugriffen, Content-Type application/json. Anlage: kind (event, task, shopping), title, optional date (YYYY-MM-DD; bei event erforderlich). Abschluss: done (boolean). Server erzeugt ID, created_by und done. Keine freie Identitätsangabe. Keine Löschfunktion oder externe Seiteneffekte in v0. 400 bei falscher Eingabe, 401 ohne gültiges Token, 404 bei unbekanntem Eintrag, 409 wenn ein Termin abgeschlossen werden soll. Listen auf 1000 Einträge begrenzt, weitere Einträge werden bis zur Einführung von Pagination nicht angenommen.

NABU darf später ausschließlich fachliche Operationen ausführen und muss den tatsächlichen authentifizierten Benutzerkontext erhalten. Der Beispielclient ist absichtlich nur für Loopback, nicht für Produktionsverkehr.
