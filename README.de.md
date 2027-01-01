[English documentation](README.md)

*Bitte vergib einen* :star:, *wenn du diese Integration nützlich findest!* :blush:

# Electric Groups

![Electric Groups](custom_components/electric_groups/brand/logo.png)

[![Im Katalog des Home-Assistant-Marketplace gelistet](https://img.shields.io/badge/Marketplace-Im%20Katalog-2e7d32?logo=homeassistant&logoColor=white)](https://github.com/hacs/default/pull/15994#event-39314513595)
[![Gemeldete Home-Assistant-Installationen](https://img.shields.io/badge/dynamic/json?url=https%3A%2F%2Fanalytics.home-assistant.io%2Fcustom_integrations.json&query=%24.electric_groups.total&label=Nutzung&suffix=%20Installationen&logo=homeassistant&logoColor=white&cacheSeconds=15600)](https://analytics.home-assistant.io/integrations/)
[![Aktuelles Release](https://img.shields.io/github/v/release/jan-brinkmann/ha-electric-groups?label=release)](https://github.com/jan-brinkmann/ha-electric-groups/releases/latest)
![Commits seit dem letzten Release](https://img.shields.io/github/commits-since/jan-brinkmann/ha-electric-groups/latest)
[![Monatliche Commit-Aktivität](https://img.shields.io/github/commit-activity/m/jan-brinkmann/ha-electric-groups)](https://github.com/jan-brinkmann/ha-electric-groups/commits/main)
[![Status der Marketplace-Validierung](https://img.shields.io/github/actions/workflow/status/jan-brinkmann/ha-electric-groups/validate.yml?branch=main&label=Validate&logo=github&logoColor=white)](https://github.com/jan-brinkmann/ha-electric-groups/actions/workflows/validate.yml)

Electric Groups fasst in Home Assistant Energieverbrauch (kWh) und Leistungsaufnahme (W) verschiedener Geräte zu Gruppen zusammen. Jede Gruppe erscheint als virtuelles Gerät.

## Kernfunktionen

- Mit **Summengruppen** den Verbrauch und die aktuelle Leistung ausgewählter Geräte und einzelner Sensoren addieren.
- Die Mitgliedschaft von Geräten für Energie, Leistung und die Anzahl eingeschalteter Geräte auf einen Zeitraum begrenzen.
- In **Differenzgruppen** die Messwerte ausgewählter Verbraucher vom Gesamtwert eines vorgeschalteten Zählers abziehen und so den Restverbrauch ermitteln.
- Die **Energiehistorie** aus aufgezeichneten Statistiken für das **Energie-Dashboard** übernehmen oder neu aufbauen. So lässt sich auch der Verbrauch vor und nach einem Zählerwechsel zusammenführen.
- In der **Mitgliederübersicht** aktuelle Messwerte und den Verbrauch für voreingestellte oder eigene Zeiträume vergleichen. Mitglieder sortieren und nach Verbrauch oder Einschaltzustand filtern.
- Relais und Lichter einer Summengruppe mit dem optionalen **Gruppenschalter** gemeinsam ein- und ausschalten.
- **Eingeschaltete Geräte** anhand von Relais- und Lichtzuständen, zugeordneten Ein/Aus-Entitäten oder Leistungsschwellen zählen.
- Fehlende Messwerte und Abweichungen mit **Diagnosesensoren** nachvollziehen. Nach einem Ausfall füllt Electric Groups Lücken in der Energiehistorie der Gruppe durch Interpolation zwischen gültigen Messwerten.

## Summen- und Differenzgruppen

### Summengruppe

Eine **Summengruppe** zeigt, was die ausgewählten Verbraucher zusammen benötigen. Sie addiert den Energieverbrauch in kWh und die aktuelle Leistung in W jeweils separat. So kannst du zum Beispiel die Leuchten eines Raums gemeinsam auswerten. Haben zwei Leuchten im selben Zeitraum 0,1 kWh und 0,2 kWh verbraucht, sind es zusammen 0,3 kWh. Ziehen sie gleichzeitig 15 W und 25 W, zeigt der Leistungssensor 40 W.

#### Energiehistorie beim erneuten Anlernen oder Austausch eines Messgeräts

Wenn du ein Messgerät erneut anlernst oder ersetzt, kann eine Summengruppe den Verbrauch vor und nach dem Wechsel in einer gemeinsamen Energiehistorie zusammenführen. Sind beide Energieentitäten noch auswählbar, wähle sie beim Anlegen der Gruppe aus und aktiviere **Energiehistorie übernehmen**. Die Gruppe übernimmt die vorhandenen Langzeitstatistiken beider Entitäten.

Wenn das alte Messgerät nach dem Wechsel nicht mehr verfügbar ist, rechnet die Gruppe bei ausgeschaltetem Schalter **Alle Entitäten erforderlich** mit den Messwerten des neuen Geräts weiter.

#### Beispiel mit Manual Energy Metering

Nach dem erneuten Anlernen oder dem Austausch eines Messgeräts liefert eine neue Entität die Messwerte. Die alte Entität fehlt in Home Assistant, ihre Langzeitstatistik ist aber noch vorhanden. Mit [Manual Energy Metering](https://github.com/jan-brinkmann/ha-manual-energy-metering#managing-meter-readings) kannst du daraus einen manuellen Zähler für den bisherigen Verbrauch anlegen.

1. Öffne **Einstellungen → Geräte & Dienste → Integration hinzufügen → Manuelle Energiemessung**. Wähle **Energy-Dashboard-Zähler exportieren**, suche die alte Statistik-ID und exportiere die Stundenwerte als CSV in **kWh**.
2. Öffne denselben Dialog erneut und wähle **Exportierte CSV-Datei importieren**. Importiere die Datei in derselben Home-Assistant-Instanz als neuen manuellen Zähler.
3. Erstelle in Electric Groups eine Summengruppe. Wähle unter **Energiesensoren** den Sensor des manuellen Zählers und den aktuellen Energiesensor des Messgeräts. Falls das Messgerät auch Leistung misst, wähle unter **Leistungssensoren** den aktuellen Leistungssensor aus.
4. Aktiviere **Energiehistorie übernehmen** und speichere die Gruppe. Die Gruppe führt den bisherigen Verbrauch mit den Messwerten der neuen Entität fort. Im **Energie-Dashboard** verwendest du den Energiesensor der Gruppe für den gesamten Zeitraum.

Prüfe vor dem Import, ob sich die Messzeiträume überschneiden. Der CSV-Export enthält Stundenwerte und setzt negative Stundenverbräuche auf null. Bei einem Wechsel mitten in einer Stunde lässt sich der genaue Wechselzeitpunkt aus der CSV allein nicht rekonstruieren.

Enthält deine Summengruppe den bisherigen Verbrauch bereits, kannst du beim nächsten Wechsel die aktuelle Entität ersetzen und **Energiehistorie neu aufbauen** ausgeschaltet lassen. Für einen späteren Neuaufbau brauchst du die Energiequellen aller Zeiträume, die du rekonstruieren möchtest.

### Differenzgruppe

Eine **Differenzgruppe** verwendet einen vorgeschalteten Zähler als Basis und zieht davon die Messwerte der ausgewählten Verbraucher ab. Damit das Ergebnis dem Verbrauch der übrigen Geräte entspricht, muss die Basis auch die abzuziehenden Verbraucher erfassen. Wenn der Basiszähler auch Leistung misst, kann die Gruppe auf dieselbe Weise die aktuelle Leistung der übrigen Geräte berechnen.

Eine smarte Zwischensteckdose misst zum Beispiel den Gesamtverbrauch an einer Mehrfachsteckdose. Zwei weitere Zwischensteckdosen an der Leiste messen einen Monitor und einen Computer einzeln. Die vorgeschaltete Zwischensteckdose ist das Basisgerät, die anderen beiden sind Mitglieder der Differenzgruppe. Misst die Basis 10 kWh und verbrauchen Monitor und Computer im selben Zeitraum 3 kWh und 5 kWh, bleiben 2 kWh für die übrigen Geräte an der Leiste.

## Installation

Voraussetzung ist Home Assistant ab 2026.11.2.

<!-- ha-marketplace:exclude-start -->

### Über den Marketplace

Electric Groups ist im Marketplace-Katalog verfügbar. Du kannst die Integration ohne GitHub-Anmeldung installieren.

[![Electric Groups im Home-Assistant-Marketplace öffnen](https://my.home-assistant.io/badges/marketplace_repository.svg)](https://my.home-assistant.io/redirect/marketplace_repository/?owner=jan-brinkmann&repository=ha-electric-groups&category=integration)

1. Öffne in Home Assistant **Einstellungen → Marketplace** und suche nach **Electric Groups**.
2. Öffne **Electric Groups**, wähle **Installieren** und bestätige die Installation. Wenn Home Assistant einen Neustart anfordert, führe ihn aus.

Wenn du Electric Groups bereits per Link hinzugefügt hast, verwendet der Marketplace dafür automatisch den Katalogeintrag.

### Manuelle Installation

1. Lade ein ZIP-Archiv aus dem GitHub-Repository herunter. Eine veröffentlichte Version findest du unter **Releases → Source code (zip)**, den aktuellen Stand unter **Code → Download ZIP**. Entpacke das Archiv.
2. Öffne das Home-Assistant-Konfigurationsverzeichnis, in dem `configuration.yaml` liegt. Bei Home Assistant OS ist das üblicherweise `/config`. Bei Home Assistant Container ist es der Ordner, den du als `/config` eingebunden hast. [Konfigurationsverzeichnis finden](https://www.home-assistant.io/docs/configuration/#to-find-the-configuration-directory)
3. Kopiere aus dem Archiv den kompletten Ordner `custom_components/electric_groups` in den Ordner `custom_components` deiner Home-Assistant-Konfiguration. Lege `custom_components` an, falls der Ordner noch fehlt. Danach liegt `manifest.json` unter `custom_components/electric_groups/manifest.json`, relativ zum Konfigurationsverzeichnis.
4. Starte Home Assistant neu.

<!-- ha-marketplace:exclude-end -->

### Electric Groups einrichten

Wenn der Marketplace nach der Installation den Einrichtungsdialog öffnet, bestätige dort die Einrichtung. Andernfalls öffne **Einstellungen → Geräte & Dienste → Integration hinzufügen**, suche nach **Electric Groups** und bestätige die einmalige Einrichtung.

## Gruppen erstellen und bearbeiten

### Gruppe erstellen

1. Öffne **Einstellungen → Geräte & Dienste → Electric Groups** und wähle **Summengruppe hinzufügen** oder **Differenzgruppe hinzufügen**.
2. Trage unter **Gruppenname** ein, wie das virtuelle Gerät in Home Assistant heißen soll.
3. Wähle das **Basisgerät**.

   - Bei einer Summengruppe ist die Auswahl optional. Die Gruppe addiert alle aktivierten, kompatiblen Energie- und Leistungssensoren des Basisgeräts. Jeder Sensor zählt einmal, auch wenn du ihn zusätzlich als Mitglied auswählst.
   - Bei einer Differenzgruppe brauchst du ein Basisgerät mit genau einem aktivierten, kompatiblen Energiesensor. Die Gruppe bekommt einen Leistungssensor, wenn das Basisgerät mindestens einen aktivierten, kompatiblen Leistungssensor hat.

4. Wähle die übrigen Geräte und Sensoren aus. Eine Differenzgruppe braucht mindestens ein Mitglied. Bei einer Summengruppe kann das Basisgerät allein die Messwerte liefern.

   - Bei einer Summengruppe wählst du unter **Geräte**, **Energiesensoren** und **Leistungssensoren** aus, welche Werte addiert werden sollen.
   - Bei einer Differenzgruppe legst du unter **Abzuziehende Geräte**, **Abzuziehende Energiesensoren** und **Abzuziehende Leistungssensoren** fest, welche Werte vom Basisgerät abgezogen werden sollen.

5. Aktiviere bei Bedarf **Energiehistorie übernehmen**, um die Verbrauchshistorie der Gruppe aus den vorhandenen Langzeitstatistiken der ausgewählten Energieentitäten zu berechnen. Der Energiesensor der Gruppe lässt sich zum Energie-Dashboard hinzufügen, um diese Historie dort anzuzeigen.
6. Aktiviere bei Bedarf **Gruppensensoren auf dem Basisgerät anzeigen**. Diese Option ist standardmäßig ausgeschaltet.
7. Bestätige die Auswahl. Die Sensoren findest du auf der Geräteseite der Gruppe.

Wenn du die Anzeige auf dem Basisgerät aktivierst, erscheinen die Gruppenwerte für Energie und Leistung zusätzlich auf der Geräteseite, die die Integration des Basisgeräts in Home Assistant angelegt hat. Die zusätzlichen Sensoren tragen den Gruppennamen.

Der zusätzliche **Energiesensor** übernimmt den vorhandenen Verlauf der Gruppe einschließlich der Kurz- und Langzeitstatistiken. Das gilt auch für bereits aktivierte Anzeigen nach einem Update. Der Recorder muss beide Energiesensoren aufzeichnen. Home Assistant speichert die Werte je Entität. Electric Groups berechnet die Gruppenenergie einmal und verwendet die vorhandenen Messwerte für die zusätzliche Anzeige. Der Verlauf des zusätzlichen **Leistungssensors** beginnt mit dem Einschalten der Anzeige.

Wähle im Energie-Dashboard für die Gruppenenergie nur einen der beiden Energiesensoren aus. Beide stehen für denselben Verbrauch.

Wenn du ein Gerät als Mitglied auswählst, übernimmt die Gruppe beim Speichern alle seine aktivierten, kompatiblen Sensoren für die Messgrößen, die sie berechnet. Liefert das Gerät sowohl einen Gesamtwert als auch Werte für einzelne Kanäle, wähle die gewünschten Sensoren einzeln aus, um Doppelzählungen zu vermeiden. Derselbe Sensor zählt einmal, auch wenn du ihn auf beiden Wegen auswählst.

Bei einer Summengruppe bleibt der Gruppensensor für eine Messgröße ohne ausgewählte Entitäten nicht verfügbar.

### Zeitfenster für die Mitgliedschaft

Aktiviere beim Erstellen oder Bearbeiten einer Gruppe **Zeitfenster konfigurieren**. Füge für jedes befristete Gerät einen Eintrag hinzu. Wähle ein **Startdatum**, ein **Enddatum** oder beide. Zu jedem Datum kannst du eine Uhrzeit auf die Minute genau angeben. Ohne Uhrzeit zählt der ganze Tag in der Zeitzone von Home Assistant. Mit Uhrzeit beginnt die Mitgliedschaft zur **Startzeit** und endet genau zur **Endzeit**. Bei einem Zählerwechsel um 10:17 Uhr wählst du für den alten Zähler 10:17 Uhr als Endzeit und für den neuen als Startzeit.

Ohne Eintrag gilt die Mitgliedschaft unbegrenzt. Das gilt auch für bestehende Gruppen. Entferne den Eintrag, um eine Begrenzung aufzuheben. Die Daten gelten für alle ausgewählten Energie- und Leistungssensoren des Geräts, auch bei Einzelauswahl. Das Basisgerät und Sensoren ohne Gerät zählen in beiden Gruppentypen durchgehend. Wenn du ein Mitglied zum Basisgerät machst, entfernt die Gruppe sein bisheriges Zeitfenster.

Zu Beginn der Mitgliedschaft setzt die Gruppe beim aktuellen Zählerstand an. Nach dem Ende bleibt der bisherige Verbrauch erhalten. Die Leistung und die Anzahl eingeschalteter Geräte wechseln an beiden Grenzen automatisch. **Alle Entitäten erforderlich** berücksichtigt nur die gerade aktiven Messquellen. Der Gruppenschalter richtet sich nach der Geräteauswahl.

Beim **Import**, beim bestätigten **Neuaufbau der Energiehistorie** und in der Mitgliederübersicht verwendet die Gruppe die aufgezeichneten Verbrauchsstatistiken. Liegt eine Zeitgrenze innerhalb eines Fünf-Minuten-Intervalls, nutzt die Integration die gespeicherten Zählerstände für den Teil des Intervalls innerhalb der Mitgliedschaft. Fehlen diese Zählerstände, zählt der Verbrauch zwischen den verfügbaren Statistikwerten innerhalb des Zeitfensters.

Du kannst Zeitfenster jederzeit hinzufügen, ändern oder entfernen. Die bisherige Energiehistorie bleibt beim Speichern erhalten. Für eine rückwirkende Neuberechnung aktiviere beim Bearbeiten **Energiehistorie neu aufbauen** und bestätige den Neuaufbau. Das geht auch später.

### Mitgliederübersicht

Der Konfigurationslink unter **Geräteinformationen** auf der Geräteseite der Gruppe öffnet die Mitgliederübersicht. Die Tabellen zeigen die Gruppen- und Sensorwerte einheitlich in kWh für Energie und in W für Leistung. Pro Sensor stehen dort seine Rolle in der Berechnung und bei Bedarf ein Hinweis auf fehlende Werte oder ausstehende Zählerstandsmeldungen. Das Basisgerät und Sensoren ohne Gerät haben eigene Tabellen. Ein Klick auf den Gerätenamen öffnet die Geräteseite. Über **Energie** oder **Leistung** darunter öffnest du die jeweilige Entität. Unter **Gruppenwerte** sind die Messgrößen ebenfalls verlinkt. Sensoren ohne Gerät öffnest du über ihren Namen.

Unter **Zeitraum für den Energieverbrauch** kannst du den Verbrauch der Gruppe und ihrer Zähler für heute, gestern, diese Woche, den aktuellen oder letzten Monat, das aktuelle oder letzte Kalenderjahr oder für die letzten 24 Stunden, 7 Tage, 30 Tage oder 365 Tage anzeigen. Kalenderzeiträume folgen der Zeitzone von Home Assistant und Wochen beginnen am Montag. Rollierende Zeiträume zählen in 24-Stunden-Tagen zurück. Die Sortierung nach Energieverbrauch verwendet ebenfalls den ausgewählten Zeitraum.

Jede Zeitraumvorauswahl füllt **Startdatum** und **Enddatum** passend aus. Ändere eines der Felder oder wähle **Benutzerdefiniert**, um Kalendertage in der Zeitzone von Home Assistant festzulegen. Das Enddatum zählt mit. Reicht der Zeitraum bis heute, fließen die bisher aufgezeichneten Werte des laufenden Tages ein.

Dein Browser speichert Zeitraum, Datumsangaben, Filter, Sortierung und Schalter für jeden Benutzer und jede Gruppe getrennt. Bisher gemeinsam gespeicherte Werte gelten in jeder Gruppe als Vorgabe, bis du die jeweilige Einstellung dort änderst.

Wenn du erneut **Benutzerdefiniert** auswählst, stellt der Browser den zuletzt für diese Gruppe eingegebenen Zeitraum wieder her. Die Vorgabe **Aktuelle Zählerstände** zeigt den aktuellen Energiewert der Gruppe und für unbegrenzte Geräte den gemeldeten Zählerstand. Dieser kann auch Verbrauch vor Beginn der Aufzeichnung enthalten.

Bei Geräten mit Zeitfenster zeigt die Übersicht auch in der Standardansicht den aufgezeichneten Verbrauch während der Mitgliedschaft. Bei einer Zeitraumwahl zählt nur die Überschneidung mit dem Zeitfenster. Liegen beide Zeiträume vollständig auseinander, zeigt die Übersicht 0 kWh. Die aktuelle Leistung erscheint nur während der Mitgliedschaft.

Mit **Nur Mitglieder mit Verbrauch** siehst du nur Geräte und Sensoren ohne Gerät mit einem Verbrauch über 0 kWh im gewählten Zeitraum. Bei einem Gerät zählt die ungerundete Summe der verfügbaren Verbrauchswerte seiner Energiesensoren, die zur Gruppenberechnung beitragen. Der Schalter ist standardmäßig aus und der Browser merkt sich die Einstellung.

Die Verbrauchswerte erfassen vollständige Fünf-Minuten- oder Stundenintervalle innerhalb des gewählten Zeitraums. Mit einem passenden Anfangswert verwenden rollierende Zeiträume an beiden Grenzen dieselbe Auflösung. Fehlt der Anfangswert, etwa weil die Aufzeichnung erst im Zeitraum begann, zeigt die Übersicht den Verbrauch zwischen dem ersten und letzten aufgezeichneten Messpunkt im Zeitraum. Ein Fünf-Minuten-Wert, den die Stundenstatistik übernimmt, zählt einmal. Liegt ohne Anfangswert nur ein Messpunkt vor, zeigt die Übersicht **Zu wenige Statistikwerte** an. Bei einem Zeitraum ohne abgeschlossene Statistikintervalle steht dort **Keine Statistikdaten verfügbar**. Bei automatischer Aktualisierung fragt die Übersicht jede Minute neue Statistikwerte ab.

Der Schalter **Automatisch aktualisieren** ist standardmäßig aktiv. Schalte ihn aus, um die angezeigten Messwerte, Zeitraumdaten, Einschaltzustände und Hinweise festzuhalten. Beim Wiedereinschalten zeigt die Übersicht sofort den neuesten Stand.

Der Schalter **kWh auf drei Nachkommastellen begrenzen** ist standardmäßig aktiv und rundet die kWh-Anzeige in diesen Tabellen bei Bedarf kaufmännisch. Der Browser merkt sich beide Einstellungen.

Unter **Mitglieder sortieren nach** kannst du Geräte und Sensoren ohne Gerät nach Name, Leistung oder Energieverbrauch sortieren. Bei Leistung und Energie stehen die höchsten verfügbaren Werte zuerst. Pro Gerät zählt die Summe seiner verfügbaren Messwerte, die für diese Messgröße in die Gruppe eingehen. Das Basisgerät steht vor den übrigen Mitgliedern. Die Reihenfolge wird beim Laden, bei der Auswahl einer Sortierung oder über **Erneut sortieren** festgelegt. Bei automatischen Aktualisierungen erscheinen die sichtbaren Mitglieder in dieser Reihenfolge. Bei pausierter Aktualisierung verwendet die Sortierung die angezeigten Werte.

Der Schalter **Namenspräfixe ausblenden** wirkt nur in der Mitgliederübersicht. Dort erscheint `MQTT Badezimmer` als `Badezimmer` und wird bei der Sortierung nach Namen unter B einsortiert. Der Schalter ist standardmäßig aus. Unter **Einstellungen → Geräte & Dienste → Electric Groups → Konfigurieren** kannst du die gemeinsame Liste **Namenspräfixe** für alle Gruppen bearbeiten. Gib die Präfixe zeilenweise oder durch Kommas getrennt ein.

Die Vorgaben stehen in `custom_components/electric_groups/name_prefixes.txt`. Home Assistant liest Änderungen an dieser Datei beim nächsten Start ein. Bei einer leeren oder fehlenden Datei ist die Vorgabe leer. Du kannst im Konfigurationsdialog eigene Präfixe eintragen oder eine leere Liste speichern.

Der Diagnosesensor **Abweichung** ist standardmäßig deaktiviert. Aktiviere ihn bei Bedarf unter **Einstellungen → Geräte & Dienste → Entitäten**. Nach der Aktivierung erscheint er auf dem Gruppengerät und als **Abweichung (aktuell)** in der Mitgliederübersicht. Er zieht die nach Rolle verrechneten, bestätigten Zählerstände vom aktuellen Energiewert der Gruppe ab. Die Berechnung verwendet ungerundete Werte.

Bei einem Mitglied mit Startdatum zählt für die Abweichung nur die Änderung seit dem Anfangsstand. Nach einem Zählerreset gilt der neue Zählerstand. Nach dem Ende der Mitgliedschaft bleibt der letzte Vergleichswert im Zeitfenster erhalten. Die Abweichung benötigt bestätigte Messwerte aller aktuell berücksichtigten Energiezähler.

Beim Übernehmen oder Neuaufbauen der Energiehistorie berechnet die Integration auch die historischen Abweichungen. Sie verwendet die Zählerstände der im jeweiligen Intervall berücksichtigten Quellen. Fehlende Vergleichswerte bleiben als Lücken erhalten. Die Berechnung erfolgt auch für einen noch deaktivierten Diagnosesensor, sofern der Recorder die Entität einschließt. Bereits vorhandene Abweichungsdaten lassen sich durch einen bestätigten Neuaufbau ersetzen.

### Gruppenschalter

Der **Gruppenschalter** ist bei neuen und bestehenden Summengruppen standardmäßig deaktiviert. Du findest ihn unter **Einstellungen → Geräte & Dienste → Entitäten** mit dem Filter **Deaktiviert**. Schalte in seinen Entitätseinstellungen **Aktiviert** ein, damit der Gruppenschalter auf der Geräteseite erscheint.

Auf der Geräteseite einer Summengruppe schaltet der **Gruppenschalter** die aktivierten Relais und Lichter der Mitgliedsgeräte gemeinsam ein oder aus. Das gilt auch für Mitgliedsgeräte, die du über einen ihrer Energie- oder Leistungssensoren ausgewählt hast. In einer reinen Messgruppe bleibt der Gruppenschalter nicht verfügbar, bis ein Mitglied eine passende Schaltentität bereitstellt.

Standardmäßig zeigt der Gruppenschalter **Ein**, sobald mindestens eine seiner Schaltentitäten an ist. Aktiviere beim Erstellen oder Bearbeiten der Summengruppe **Alle Schaltentitäten müssen an sein**, damit der Gruppenschalter erst dann **Ein** anzeigt, wenn alle an sind.

### Eingeschaltete Geräte

Der Sensor **Eingeschaltete Geräte** erscheint auf dem Gruppengerät und in der Mitgliederübersicht. Standardmäßig zählt jedes Mitglied einmal, wenn mindestens eines seiner eigenen Relais oder Lichter eingeschaltet ist. Du kannst auch Geräte mit Schalter oder Licht ohne eigenen Stromzähler aufnehmen. Einschalterkennung und Gruppenschalter berücksichtigen nur die übrigen Mitglieder der Gruppe. Das Zeitfenster des Mitglieds gilt für alle Arten der Einschalterkennung.

Neben dem Gerätenamen steht, mit welcher Anzahl das Mitglied zum Gesamtwert beiträgt. Aktiviere **Nur eingeschaltete Geräte**, um nur Mitglieder mit einem bestätigten Beitrag anzuzeigen. Der Schalter ist standardmäßig aus. Dein Browser merkt sich die Einstellung.

Aktiviere beim Erstellen oder Bearbeiten der Gruppe **Einschalterkennung konfigurieren**. Pro Mitglied kannst du eine der folgenden Einstellungen wählen.

- Unter **Ein/Aus-Entitäten je Gerät** wählst du das Mitglied und fügst Entitäten hinzu, die Schaltzustände als `on` und `off` melden, etwa Lichter, Schalter oder binäre Helfer. Ordne zum Beispiel die beiden `light`-Entitäten deiner Nachttischlampen der messenden Steckdose zu. Je nach Schaltzustand der Lampen trägt die Steckdose 0, 1 oder 2 zur Anzahl bei.
- Unter **Leistungsschwellen** kannst du einen Leistungssensor eines ausgewählten Geräts oder eine einzeln ausgewählte Leistungsentität eines Gruppenmitglieds verwenden. Bei einer Lampe mit herkömmlichem Bewegungsmelder kannst du so den vorgelagerten Leistungsmesser nutzen. Mit einer Schwelle von 10 W zählt das Gerät ab genau 10 W einmal mit.

Die Mitgliederübersicht markiert fehlende Messwerte oder Schaltzustände. Der Sensor zählt weiterhin die bestätigten Einschaltzustände. Leere beide Einstellungen für ein Mitglied, damit wieder seine eigenen Relais oder Lichter zählen.

### Gruppe bearbeiten oder entfernen

Öffne unter **Einstellungen → Geräte & Dienste → Electric Groups** das Menü neben der Gruppe. Dort kannst du die Gruppe bearbeiten oder entfernen. Beim Bearbeiten kannst du den Namen, die Auswahl der Geräte und Sensoren, das Basisgerät und die Anzeige der Gruppensensoren ändern. Bei einer Summengruppe kannst du das Basisgerät auch entfernen.

Wenn ein als Mitglied ausgewähltes Gerät neue kompatible Sensoren bekommt, speichere die Gruppe erneut, um diese Sensoren einzubeziehen. Lass die Option **Energiehistorie neu aufbauen** deaktiviert, wenn die Gruppe ab dem bisherigen Verbrauch weiterrechnen soll. Der erste Messwert eines neu hinzugefügten Zählers dient dann als Ausgangspunkt für die weitere Berechnung.

### Energiehistorie neu aufbauen

Aktiviere beim Bearbeiten einer Summen- oder Differenzgruppe **Energiehistorie neu aufbauen**. Das geht auch beim Hinzufügen oder Entfernen von Mitgliedern. Bestätige im anschließenden Dialog das Löschen der bisherigen Verläufe. Die Integration berechnet die Werte aus den aufgezeichneten Energiestatistiken der gewählten Quellen neu. Sie ersetzt die Verläufe und Kurz- und Langzeitstatistiken für Gruppenenergie, Abweichung und den zusätzlichen Energiesensor auf dem Basisgerät, falls die Anzeige aktiviert ist. Daraus berechnet sie auch den Startwert für die laufende Verbrauchserfassung. Sind keine Energiestatistiken verfügbar, beginnt die Aufzeichnung neu.

## Energie und Leistung

Der **Leistungssensor** zeigt die aktuelle Leistung in W. Der **Energiesensor** berechnet den Verbrauch in kWh aus den Änderungen der Zählerstände. Ohne Historienimport beginnt der Gruppenverbrauch bei 0 kWh.

Bei einer Differenzgruppe veröffentlicht der Energiesensor im Normalbetrieb einen aktualisierten Gruppenwert, sobald der Basiszähler einen Zählerstand meldet. Weil die Zähler zu unterschiedlichen Zeitpunkten melden, kann der Gruppenwert vorübergehend sinken. Das passiert etwa, wenn die abzuziehenden Zähler ihren Verbrauch früher melden und ihre Zählerstände seit der letzten Veröffentlichung insgesamt stärker gestiegen sind als der Zählerstand der Basis.

Die Abweichung kann sich aus unterschiedlichen Startzählerständen oder aus neueren Meldungen der Mitglieder vor der nächsten Meldung des Basisgeräts ergeben.

Beim **Import der Energiehistorie** verrechnet die Gruppe die bereits aufgezeichneten Verbrauchsdaten. Bei einem Zähler ohne Verlaufsdaten dient der erste aktuelle Messwert als Ausgangspunkt. Wenn du die Verlaufsaufzeichnung eingeschränkt hast, achte darauf, dass Home Assistant auch den Energiesensor der Gruppe aufzeichnet.

## Wenn Geräte nicht verfügbar sind

Geräte können vorübergehend nicht verfügbar sein, etwa wenn ein Cloud-Dienst ausfällt oder die Funkverbindung abbricht.

Auf der Geräteseite jeder Gruppe findest du unter **Konfiguration** den Schalter **Alle Entitäten erforderlich**. Die Einstellung wird pro Gruppe gespeichert. Energie- und Leistungssensor prüfen jeweils ihre eigenen Quellen.

- **Ein (Standard für neue Gruppen).** Ist eine Energie- oder Leistungsentität nicht verfügbar, wird der entsprechende Gruppensensor ebenfalls als nicht verfügbar angezeigt. Nach einem Ausfall zeigt der Energiesensor erst wieder einen Wert an, wenn alle Energieentitäten wieder verfügbar sind und danach jeweils einen Messwert gemeldet haben. Auch eine erneute Meldung mit demselben Zählerstand zählt.
- **Aus.** Die Gruppe rechnet mit den verfügbaren Messwerten. Meldet ein Energiezähler nach einem Ausfall wieder einen Wert, zählt die Gruppe ab seinem letzten bestätigten Stand weiter. Während für einen Zähler eine Bestätigung aussteht, tragen die übrigen Zähler weiter zum Gruppenwert bei. Fallen alle ausgewählten Leistungssensoren einer Summengruppe aus, zeigt sie 0 W. Eine Differenzgruppe braucht mindestens einen verfügbaren Basis-Leistungswert, um die Leistung anzuzeigen.

Bei Energiezählern mit der Zustandsklasse `total_increasing` behält die Integration bei Rückgängen bis zehn Prozent den letzten bestätigten Stand. Einen größeren Rückgang ohne gemeldeten Reset bestätigt eine steigende Meldung, die noch mehr als zehn Prozent unter dem letzten bestätigten Stand liegt. Während die Bestätigung aussteht, zeigt der Diagnosesensor für Abweichung „Nicht verfügbar“. Bei eingeschaltetem Schalter gilt das auch für den Gruppen-Energiesensor.

Nach einem Ausfall interpoliert die Integration die Energiewerte der Gruppe rückwirkend linear vom letzten gültigen Wert vor dem Ausfall bis zum ersten gültigen Wert danach. Auch bereits gespeicherte Lücken werden beim Laden der Integration geschlossen, wenn der Recorder beide Messwerte noch hat. Die Zwischenwerte erscheinen im Sensorverlauf und im Energie-Dashboard. Öffne einen bereits angezeigten Verlauf erneut, um die rückwirkenden Änderungen zu sehen.

### Status der Energie- und Leistungsquellen

Unter **Diagnose** auf der Geräteseite zeigen **Status der Energiequellen** und **Status der Leistungsquellen**, welche Messwerte der Gruppe zur Verfügung stehen und warum ein Gruppenwert gegebenenfalls fehlt.

| Status | Messgröße | Alle Entitäten erforderlich | Bedeutung |
| --- | --- | --- | --- |
| Alle Quellen verfügbar | Energie und Leistung | Ein oder aus | Alle aktuell berücksichtigten Quellen liefern gültige Messwerte. Der Gruppensensor ist verfügbar. |
| Alle Quellen außerhalb ihres Zeitfensters | Energie und Leistung | Ein oder aus | Die Summengruppe zeigt den bisherigen Verbrauch und 0 W. |
| Messwert aus einem Teil der Quellen | Energie und Leistung | Aus | Nur ein Teil der Quellen trägt zum Gruppenwert bei. Die Details zeigen fehlende Messwerte und ausstehende Bestätigungen. Bei der Leistung einer Differenzgruppe ist mindestens ein gültiger Basis-Leistungswert verfügbar. |
| Erforderliche Quellen fehlen | Energie und Leistung | Ein | Nur ein Teil der Quellen liefert gültige Messwerte. Weil die Gruppe Werte von allen Quellen benötigt, ist der Gruppensensor nicht verfügbar. |
| Keine Messwerte verfügbar | Energie und Leistung | Ein oder aus | Mindestens eine Quelle ist konfiguriert. Für diese Messgröße liegt derzeit kein verwendbarer Messwert vor. Die Details zeigen ausstehende Bestätigungen. Bei ausgeschaltetem Schalter kann der bisherige Energieverbrauch sichtbar bleiben. Eine Summengruppe zeigt dann 0 W an. |
| Keine Quellen konfiguriert | Energie und Leistung | Ein oder aus | Für diese Messgröße sind der Gruppe keine Quellen zugeordnet. |
| Wartet auf neue Zählerstände | Energie | Ein | Alle Energiequellen sind verfügbar. Die Gruppe wartet auf Zählerstandsmeldungen zur Wiederaufnahme nach einem Ausfall oder zur Bestätigung eines möglichen Resets. |
| Energiehistorie wird übernommen | Energie | Ein oder aus | Die Gruppe importiert Verbrauchsdaten aus dem Recorder. Der Gruppen-Energiesensor ist während des Imports nicht verfügbar. |
| Kein Basis-Leistungswert verfügbar | Leistung einer Differenzgruppe | Ein oder aus | Keine Leistungsquelle des Basisgeräts liefert einen gültigen Messwert. Die Gruppenleistung ist auch bei ausgeschaltetem Schalter nicht verfügbar. |
| Messsensor inaktiv | Energie und Leistung | Ein oder aus | Für diese Messgröße sind Quellen konfiguriert. Der Gruppensensor ist inaktiv, etwa wenn seine Entität in Home Assistant deaktiviert ist. |

Die Details zeigen die Anzahl verfügbarer und aktuell berücksichtigter Quellen sowie die Entitäts-IDs der Quellen mit fehlenden Messwerten, ausstehenden Meldungen oder außerhalb ihres Zeitfensters. Der Diagnosedownload enthält dieselben Statusangaben und verwendet für die Quellen neutrale Bezeichnungen.

Wenn alle Energieentitäten nach einem Ausfall wieder gültige Werte anzeigen und nach einer Minute noch Meldungen fehlen, erscheint die Gruppe unter **Einstellungen → Reparaturen**. Nach einem Neustart beginnt diese Wartezeit frühestens, wenn Home Assistant vollständig gestartet ist.

Der Dialog nennt die Energieentitäten, deren Meldungen noch fehlen, und verlinkt ihre Geräte, sofern sie in Home Assistant hinterlegt sind. Mit **Reparieren** übernimmt der Energiesensor der Gruppe einmalig die aktuell angezeigten Zählerstände. Wenn du den Dialog schließt, wartet der Energiesensor weiter auf die ausstehenden Meldungen. Du kannst den Eintrag später erneut öffnen.

## Beispiel für das Energie-Dashboard

Für die Mehrfachsteckdose aus dem Beispiel oben lassen sich im Energie-Dashboard die Einzelsensoren für Monitor und Computer und der Energiesensor der Differenzgruppe für die übrigen Geräte verwenden. Ein zusätzlicher Eintrag der vorgeschalteten Zwischensteckdose unter den Einzelgeräten würde den Verbrauch doppelt zählen. Wenn die Zähler zu unterschiedlichen Zeiten melden, kann der Wert der Differenzgruppe vorübergehend sinken oder negativ werden.

## Lizenz

Dieses Projekt wird unter der [MIT-Lizenz](LICENSE) veröffentlicht. Sie erlaubt
insbesondere die private und kommerzielle Nutzung, Änderung, Weiterentwicklung und
Weitergabe. Bei Kopien oder wesentlichen Teilen der Software müssen der
Copyright-Hinweis und der Lizenztext erhalten bleiben.

Teile dieses Projekts wurden mit Unterstützung generativer KI, darunter OpenAI
Codex, erstellt und anschließend menschlich geprüft und weiterbearbeitet. Daraus
entstehen keine zusätzlichen Einschränkungen gegenüber der MIT-Lizenz.
