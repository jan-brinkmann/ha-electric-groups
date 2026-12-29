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
- In **Differenzgruppen** die Messwerte ausgewählter Verbraucher vom Gesamtwert eines vorgeschalteten Zählers abziehen und so den Restverbrauch ermitteln.
- Die **Energiehistorie** aus aufgezeichneten Statistiken für das **Energie-Dashboard** übernehmen oder neu aufbauen. So lässt sich auch der Verbrauch vor und nach einem Zählerwechsel zusammenführen.
- Die **Energie- oder Leistungshistorie** bei einem Gerätewechsel fortführen und die neuen Sensoren direkt auf der Geräteseite des aktuellen Zählers anzeigen.
- In der **Mitgliederübersicht** aktuelle Messwerte und den Verbrauch für voreingestellte oder eigene Zeiträume vergleichen. Mitglieder sortieren und nach Verbrauch oder Einschaltzustand filtern.
- Relais und Lichter einer Summengruppe mit dem optionalen **Gruppenschalter** gemeinsam ein- und ausschalten.
- **Eingeschaltete Geräte** anhand von Relais- und Lichtzuständen, zugeordneten Ein/Aus-Entitäten oder Leistungsschwellen zählen.
- Fehlende Messwerte und Abweichungen mit **Diagnosesensoren** nachvollziehen. Nach einem Ausfall füllt Electric Groups Lücken in der Energiehistorie der Gruppe durch Interpolation zwischen gültigen Messwerten.

## Energie- und Leistungshistorie bei einem Gerätewechsel fortführen

Wenn du ein Messgerät austauschst oder über eine andere Integration neu anlernst, führt Electric Groups die Messgrößen fort, die beide Geräte liefern. Haben beide Geräte Energie- und Leistungssensoren, werden beide Historien gemeinsam übernommen. Misst eines der Geräte nur Leistung, genügt ein Leistungssensor am anderen Gerät. Für Energie gilt dasselbe. Für jede fortgeführte Messgröße braucht der Recorder eine bisherige Statistik.

1. Öffne **Einstellungen → Geräte & Dienste → Electric Groups → Energie- und Leistungshistorie fortführen**.
2. Gib einen gemeinsamen Namen ein, etwa **Waschmaschine**.
3. Wähle **Altes Gerät** und **Neues Gerät** und speichere. Electric Groups wählt die passenden Sensoren automatisch aus. Gibt es mehrere Sensoren für dieselbe Messgröße, wähle den gewünschten Kanal im Dialog aus.

Ist das alte Gerät oder seine Integration schon entfernt, lass **Altes Gerät** frei und wähle die noch vorhandene **Bisherige Energiestatistik**, **Bisherige Leistungsstatistik** oder beide. Du kannst auch die Statistik einer früheren Fortführung auswählen. Die aktuellen Sensoren kannst du einzeln angeben oder über **Neues Gerät** ermitteln lassen.

Auf der neuen Geräteseite erscheint pro fortgeführter Messgröße ein zusätzlicher Sensor. Im Beispiel lauten die Entitäts-IDs bei freier Namenswahl `sensor.waschmaschine_energy` und `sensor.waschmaschine_power`. Electric Groups liest die Originalsensoren und ihre aufgezeichneten Daten nur aus.

Jede Fortführung hat zusätzlich ein eigenes logisches Gerät unter **Einstellungen → Geräte & Dienste → Electric Groups**. Dort siehst du die aktuellen Messwerte und den Quellenstatus. Die Anzeigesensoren erzeugen keine eigenen Langzeitstatistiken. Für das Energie-Dashboard verwendest du den fortgeführten Energiesensor auf dem aktuellen Messgerät.

Der Konfigurationslink unter **Geräteinformationen** öffnet die Ansicht **Gruppenmitglieder**. Sie zeigt die fortgeführten Werte und die Sensoren des aktuellen und der früheren Messgeräte. Über die Gerätenamen und Sensoren öffnest du die jeweiligen Seiten in Home Assistant. Für Energie kannst du den Verbrauch im gewählten Zeitraum vergleichen. Beim nächsten Zählerwechsel bleibt der Link erhalten.

Unter **Frühere Messgeräte** siehst du die Sensoren, deren Historie übernommen wurde. Ihre Livewerte dienen dem Vergleich. Ist ein Gerät entfernt, zeigt die Übersicht seinen gespeicherten Namen, sofern bekannt, und die bisherigen Statistiken.

Electric Groups ergänzt die Übersicht älterer Fortführungen beim Laden aus den gespeicherten Statistiken. Fehlen diese Angaben nach einem früheren Zählerwechsel, öffne das Zahnrad der Fortführung und wähle **Früheres Gerät für die Übersicht** oder die bisherige Statistik. Lass die aktuellen Sensoren ausgewählt. So ergänzt du die Übersicht ohne erneuten Import.

- **Energie.** Die verfügbaren Stunden- und Fünf-Minuten-Statistiken beider Zähler werden addiert. Hat der alte Zähler 120 kWh und der neue bereits 8 kWh Verbrauch aufgezeichnet, startet der gemeinsame Sensor bei 128 kWh. Überschneiden sich die Zeiträume, zählt der Verbrauch beider Zähler. Ohne eigene Statistik dient der erste Messwert des neuen Zählers als Ausgangspunkt. Ab dem Import zählen nur noch Änderungen des aktuellen Zählers.
- **Leistung.** Electric Groups übernimmt die noch vorhandenen Einzelmessungen und die Mittel-, Minimal- und Maximalwerte aus den Stunden- und Fünf-Minuten-Statistiken. Haben beide Zähler im selben Statistikintervall gemessen, gelten die Werte des aktuellen Zählers. Der Sensor zeigt dessen momentane Leistung in Watt. Fehlt der aktuelle Messwert, ist der Leistungssensor vorübergehend nicht verfügbar.

Beim nächsten Wechsel wählst du im Menü der Fortführung **Energie- und Leistungshistorie bearbeiten** und für jede bisher fortgeführte Messgröße den passenden Sensor des neuen Geräts. Die fortgeführten Sensoren ziehen mit ihren Entitäts-IDs und Historien auf die neue Geräteseite um. Das funktioniert auch, wenn das vorherige Gerät schon entfernt wurde.

Führst du bisher nur eine Messgröße fort, kannst du beim Bearbeiten die zweite Messgröße mit ihrer bisherigen Statistik und dem passenden aktuellen Sensor ergänzen.

Wählst du das ganze Gerät als Gruppenmitglied, verwendet die Gruppe seine eigenen Zähler. Die fortgeführten Sensoren kannst du einzeln auswählen.

## Summen- und Differenzgruppen

### Summengruppe

Eine **Summengruppe** zeigt, was die ausgewählten Verbraucher zusammen benötigen. Sie addiert den Energieverbrauch in kWh und die aktuelle Leistung in W jeweils separat. So kannst du zum Beispiel die Leuchten eines Raums gemeinsam auswerten. Haben zwei Leuchten im selben Zeitraum 0,1 kWh und 0,2 kWh verbraucht, sind es zusammen 0,3 kWh. Ziehen sie gleichzeitig 15 W und 25 W, zeigt der Leistungssensor 40 W.

#### Energiehistorie mit einer Summengruppe zusammenführen

Wenn du das Messgerät eines Verbrauchers austauschst, kann eine Summengruppe den Verbrauch vor und nach dem Wechsel in einer gemeinsamen Energiehistorie zusammenführen. Dazu wählst du beim Anlegen die Energieentitäten des alten und des neuen Messgeräts aus und aktivierst **Energiehistorie übernehmen**. Die alte Entität muss zu diesem Zeitpunkt noch auswählbar sein. Die Gruppe übernimmt die vorhandenen Langzeitstatistiken beider Messgeräte.

Wenn das alte Messgerät nach dem Wechsel nicht mehr verfügbar ist, rechnet die Gruppe bei ausgeschaltetem Schalter **Alle Entitäten erforderlich** mit den Messwerten des neuen Geräts weiter.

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
3. Wähle bei einer Differenzgruppe genau ein **Basisgerät** mit genau einem aktivierten, kompatiblen Energiesensor. Die Gruppe bekommt einen Leistungssensor, wenn das Basisgerät mindestens einen aktivierten, kompatiblen Leistungssensor hat.
4. Wähle mindestens ein Gerät oder einen einzelnen Sensor aus. Du kannst Geräte und einzelne Sensoren kombinieren.

   - Bei einer Summengruppe wählst du unter **Geräte**, **Energiesensoren** und **Leistungssensoren** aus, welche Werte addiert werden sollen.
   - Bei einer Differenzgruppe legst du unter **Abzuziehende Geräte**, **Abzuziehende Energiesensoren** und **Abzuziehende Leistungssensoren** fest, welche Werte vom Basisgerät abgezogen werden sollen.

5. Aktiviere bei Bedarf **Energiehistorie übernehmen**, um die Verbrauchshistorie der Gruppe aus den vorhandenen Langzeitstatistiken der ausgewählten Energieentitäten zu berechnen. Der Energiesensor der Gruppe lässt sich zum Energie-Dashboard hinzufügen, um diese Historie dort anzuzeigen.
6. Bestätige die Auswahl. Die Sensoren findest du auf der Geräteseite der Gruppe.

Wenn du ein Gerät als Mitglied auswählst, übernimmt die Gruppe beim Speichern alle seine aktivierten, kompatiblen Sensoren für die Messgrößen, die sie berechnet. Liefert das Gerät sowohl einen Gesamtwert als auch Werte für einzelne Kanäle, wähle die gewünschten Sensoren einzeln aus, um Doppelzählungen zu vermeiden. Derselbe Sensor zählt einmal, auch wenn du ihn auf beiden Wegen auswählst.

Bei einer Summengruppe bleibt der Gruppensensor für eine Messgröße ohne ausgewählte Entitäten nicht verfügbar.

Der Konfigurationslink unter **Geräteinformationen** auf der Geräteseite der Gruppe öffnet die Mitgliederübersicht. Die Tabellen zeigen die Gruppen- und Sensorwerte einheitlich in kWh für Energie und in W für Leistung. Pro Sensor stehen dort seine Rolle in der Berechnung und bei Bedarf ein Hinweis auf fehlende Werte oder ausstehende Zählerstandsmeldungen. Das Basisgerät einer Differenzgruppe und Sensoren ohne Gerät haben eigene Tabellen. Ein Klick auf den Gerätenamen öffnet die Geräteseite. Über **Energie** oder **Leistung** darunter öffnest du die jeweilige Entität. Unter **Gruppenwerte** sind die Messgrößen ebenfalls verlinkt. Sensoren ohne Gerät öffnest du über ihren Namen.

Unter **Zeitraum für den Energieverbrauch** kannst du den Verbrauch der Gruppe und ihrer Zähler für heute, gestern, diese Woche, den aktuellen oder letzten Monat, das aktuelle oder letzte Kalenderjahr oder für die letzten 24 Stunden, 7 Tage, 30 Tage oder 365 Tage anzeigen. Kalenderzeiträume folgen der Zeitzone von Home Assistant und Wochen beginnen am Montag. Rollierende Zeiträume zählen in 24-Stunden-Tagen zurück. Die Sortierung nach Energieverbrauch verwendet ebenfalls den ausgewählten Zeitraum.

Jede Zeitraumvorauswahl füllt **Startdatum** und **Enddatum** passend aus. Ändere eines der Felder oder wähle **Benutzerdefiniert**, um Kalendertage in der Zeitzone von Home Assistant festzulegen. Das Enddatum zählt mit. Reicht der Zeitraum bis heute, fließen die bisher aufgezeichneten Werte des laufenden Tages ein.

Der Browser merkt sich die Auswahl. Wenn du erneut **Benutzerdefiniert** auswählst, stellt er deinen zuletzt eingegebenen Zeitraum wieder her. Die Vorgabe **Aktuelle Zählerstände** zeigt die von den Geräten gemeldeten Zählerstände und den aktuellen Energiewert der Gruppe. Im Gerätezählerstand ist auch der Verbrauch enthalten, den das Gerät vor Beginn der Aufzeichnung in Home Assistant bereits gezählt hat.

Mit **Nur Mitglieder mit Verbrauch** siehst du nur Geräte und Sensoren ohne Gerät mit einem Verbrauch über 0 kWh im gewählten Zeitraum. Bei einem Gerät zählt die ungerundete Summe der verfügbaren Verbrauchswerte seiner Energiesensoren, die zur Gruppenberechnung beitragen. Der Schalter ist standardmäßig aus und der Browser merkt sich die Einstellung.

Die Verbrauchswerte erfassen vollständige Fünf-Minuten- oder Stundenintervalle innerhalb des gewählten Zeitraums. Mit einem passenden Anfangswert verwenden rollierende Zeiträume an beiden Grenzen dieselbe Auflösung. Fehlt der Anfangswert, etwa weil die Aufzeichnung erst im Zeitraum begann, zeigt die Übersicht den Verbrauch zwischen dem ersten und letzten aufgezeichneten Messpunkt im Zeitraum. Ein Fünf-Minuten-Wert, den die Stundenstatistik übernimmt, zählt einmal. Liegt ohne Anfangswert nur ein Messpunkt vor, zeigt die Übersicht **Zu wenige Statistikwerte** an. Bei einem Zeitraum ohne abgeschlossene Statistikintervalle steht dort **Keine Statistikdaten verfügbar**. Bei automatischer Aktualisierung fragt die Übersicht jede Minute neue Statistikwerte ab.

Der Schalter **Automatisch aktualisieren** ist standardmäßig aktiv. Schalte ihn aus, um die angezeigten Messwerte, Zeitraumdaten, Einschaltzustände und Hinweise festzuhalten. Beim Wiedereinschalten zeigt die Übersicht sofort den neuesten Stand.

Der Schalter **kWh auf drei Nachkommastellen begrenzen** ist standardmäßig aktiv und rundet die kWh-Anzeige in diesen Tabellen bei Bedarf kaufmännisch. Der Browser merkt sich beide Einstellungen.

Unter **Mitglieder sortieren nach** kannst du Geräte und Sensoren ohne Gerät nach Name, Leistung oder Energieverbrauch sortieren. Bei Leistung und Energie stehen die höchsten verfügbaren Werte zuerst. Pro Gerät zählt die Summe seiner verfügbaren Messwerte, die für diese Messgröße in die Gruppe eingehen. Bei einer Differenzgruppe steht das Basisgerät vor den übrigen Mitgliedern. Die Reihenfolge wird beim Laden, bei der Auswahl einer Sortierung oder über **Erneut sortieren** festgelegt. Bei automatischen Aktualisierungen erscheinen die sichtbaren Mitglieder in dieser Reihenfolge. Bei pausierter Aktualisierung verwendet die Sortierung die angezeigten Werte.

Mit **Namenspräfixe ignorieren** wird `MQTT Badezimmer` unter B (für Badezimmer) einsortiert. Der Schalter ist standardmäßig aus. Der Browser merkt sich die Sortierwahl und den Schalter für deinen Benutzer. Unter **Einstellungen → Geräte & Dienste → Electric Groups → Konfigurieren** kannst du die gemeinsame Liste **Namenspräfixe** für alle Gruppen bearbeiten. Gib die Präfixe zeilenweise oder durch Kommas getrennt ein.

Die Vorgaben stehen in `custom_components/electric_groups/name_prefixes.txt`. Home Assistant liest Änderungen an dieser Datei beim nächsten Start ein. Bei einer leeren oder fehlenden Datei ist die Vorgabe leer. Du kannst im Konfigurationsdialog eigene Präfixe eintragen oder eine leere Liste speichern.

Der Diagnosesensor **Abweichung** ist standardmäßig deaktiviert. Aktiviere ihn bei Bedarf unter **Einstellungen → Geräte & Dienste → Entitäten**. Nach der Aktivierung erscheint er auf dem Gruppengerät und als **Abweichung (aktuell)** in der Mitgliederübersicht. Er zeigt den aktuellen Energiewert der Gruppe abzüglich der zuletzt bestätigten Zählerstände in kWh. Bei einer Summengruppe werden die Zählerstände addiert. Bei einer Differenzgruppe werden die Mitglieder vom Basiswert abgezogen. Die Berechnung verwendet ungerundete Werte. Die Abweichung ist verfügbar, sobald der Gruppenwert und für jeden Energiezähler ein bestätigter Stand vorliegen.

Beim Übernehmen oder Neuaufbauen der Energiehistorie berechnet die Integration auch die historischen Abweichungen. Sie verwendet die Zählerstände aller gewählten Quellen zum selben Intervallende. Für Fünf-Minuten-Abweichungen benötigt sie Fünf-Minuten-Werte aller Quellen. Fehlende Vergleichswerte bleiben als Lücken erhalten. Die Berechnung erfolgt auch für einen noch deaktivierten Diagnosesensor, sofern der Recorder die Entität einschließt. Bereits vorhandene Abweichungsdaten lassen sich durch einen bestätigten Neuaufbau ersetzen.

### Gruppenschalter

Der **Gruppenschalter** ist bei neuen und bestehenden Summengruppen standardmäßig deaktiviert. Du findest ihn unter **Einstellungen → Geräte & Dienste → Entitäten** mit dem Filter **Deaktiviert**. Schalte in seinen Entitätseinstellungen **Aktiviert** ein, damit der Gruppenschalter auf der Geräteseite erscheint.

Auf der Geräteseite einer Summengruppe schaltet der **Gruppenschalter** die aktivierten Relais und Lichter der Mitgliedsgeräte gemeinsam ein oder aus. Das gilt auch für Mitgliedsgeräte, die du über einen ihrer Energie- oder Leistungssensoren ausgewählt hast. In einer reinen Messgruppe bleibt der Gruppenschalter nicht verfügbar, bis ein Mitglied eine passende Schaltentität bereitstellt.

Standardmäßig zeigt der Gruppenschalter **Ein**, sobald mindestens eine seiner Schaltentitäten an ist. Aktiviere beim Erstellen oder Bearbeiten der Summengruppe **Alle Schaltentitäten müssen an sein**, damit der Gruppenschalter erst dann **Ein** anzeigt, wenn alle an sind.

### Eingeschaltete Geräte

Der Sensor **Eingeschaltete Geräte** erscheint auf dem Gruppengerät und in der Mitgliederübersicht. Standardmäßig zählt jedes Mitglied einmal, wenn mindestens eines seiner eigenen Relais oder Lichter eingeschaltet ist. Du kannst auch Geräte mit Schalter oder Licht ohne eigenen Stromzähler aufnehmen. Bei einer Differenzgruppe zählen nur die abzuziehenden Mitglieder.

Neben dem Gerätenamen steht, mit welcher Anzahl das Mitglied zum Gesamtwert beiträgt. Aktiviere **Nur eingeschaltete Geräte**, um nur Mitglieder mit einem bestätigten Beitrag anzuzeigen. Der Schalter ist standardmäßig aus. Dein Browser merkt sich die Einstellung.

Aktiviere beim Erstellen oder Bearbeiten der Gruppe **Einschalterkennung konfigurieren**. Pro Mitglied kannst du eine der folgenden Einstellungen wählen.

- Unter **Ein/Aus-Entitäten je Gerät** wählst du das Mitglied und fügst Entitäten hinzu, die Schaltzustände als `on` und `off` melden, etwa Lichter, Schalter oder binäre Helfer. Ordne zum Beispiel die beiden `light`-Entitäten deiner Nachttischlampen der messenden Steckdose zu. Je nach Schaltzustand der Lampen trägt die Steckdose 0, 1 oder 2 zur Anzahl bei.
- Unter **Leistungsschwellen** kannst du einen Leistungssensor eines ausgewählten Geräts oder eine einzeln ausgewählte Leistungsentität eines Gruppenmitglieds verwenden. Bei einer Lampe mit herkömmlichem Bewegungsmelder kannst du so den vorgelagerten Leistungsmesser nutzen. Mit einer Schwelle von 10 W zählt das Gerät ab genau 10 W einmal mit.

Die Mitgliederübersicht markiert fehlende Messwerte oder Schaltzustände. Der Sensor zählt weiterhin die bestätigten Einschaltzustände. Leere beide Einstellungen für ein Mitglied, damit wieder seine eigenen Relais oder Lichter zählen.

### Gruppe bearbeiten oder entfernen

Öffne unter **Einstellungen → Geräte & Dienste → Electric Groups** das Menü neben der Gruppe. Dort kannst du die Gruppe bearbeiten oder entfernen. Beim Bearbeiten kannst du den Namen und die Auswahl der Geräte und Sensoren ändern. Bei einer Differenzgruppe kannst du auch ein anderes Basisgerät wählen.

Wenn ein als Mitglied ausgewähltes Gerät neue kompatible Sensoren bekommt, speichere die Gruppe erneut, um diese Sensoren einzubeziehen. Lass die Option **Energiehistorie neu aufbauen** deaktiviert, wenn die Gruppe ab dem bisherigen Verbrauch weiterrechnen soll. Der erste Messwert eines neu hinzugefügten Zählers dient dann als Ausgangspunkt für die weitere Berechnung.

### Energiehistorie neu aufbauen

Aktiviere beim Bearbeiten einer Summen- oder Differenzgruppe **Energiehistorie neu aufbauen**. Das geht auch beim Hinzufügen oder Entfernen von Mitgliedern. Bestätige im anschließenden Dialog das Löschen der bisherigen Verläufe. Die Integration ersetzt die Verläufe und Kurz- und Langzeitstatistiken für Gruppenenergie und Abweichung durch neu berechnete Werte aus den aufgezeichneten Energiestatistiken der gewählten Quellen. Daraus berechnet sie auch den Startwert für die laufende Verbrauchserfassung. Sind keine Energiestatistiken verfügbar, beginnt die Aufzeichnung neu.

Bei einer **Fortführung** mit Energiesensor findest du dieselbe Option unter **Energie- und Leistungshistorie bearbeiten**. Prüfe zuerst die Zähler in der Ansicht **Gruppenmitglieder**. Nach deiner Bestätigung ersetzt Electric Groups den Verlauf und die Kurz- und Langzeitstatistiken des fortgeführten Energiesensors durch die neu berechneten Werte aller hinterlegten Zähler. Die Entitäts-ID bleibt erhalten. Der Neuaufbau betrifft ausschließlich die Energiehistorie der Fortführung.

Für jeden früheren Zähler muss eine Energiestatistik im Recorder vorliegen. Fehlt eine davon, bricht Electric Groups den Neuaufbau vor dem Löschen ab. Hat der aktuelle Zähler noch keine Statistik, dient sein erster verfügbarer Messwert als Ausgangspunkt für die weitere Verbrauchserfassung.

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
| Alle Quellen verfügbar | Energie und Leistung | Ein oder aus | Alle konfigurierten Quellen liefern gültige Messwerte. Der Gruppensensor ist verfügbar. |
| Messwert aus einem Teil der Quellen | Energie und Leistung | Aus | Nur ein Teil der Quellen trägt zum Gruppenwert bei. Die Details zeigen fehlende Messwerte und ausstehende Bestätigungen. Bei der Leistung einer Differenzgruppe ist mindestens ein gültiger Basis-Leistungswert verfügbar. |
| Erforderliche Quellen fehlen | Energie und Leistung | Ein | Nur ein Teil der Quellen liefert gültige Messwerte. Weil die Gruppe Werte von allen Quellen benötigt, ist der Gruppensensor nicht verfügbar. |
| Keine Messwerte verfügbar | Energie und Leistung | Ein oder aus | Mindestens eine Quelle ist konfiguriert. Für diese Messgröße liegt derzeit kein verwendbarer Messwert vor. Die Details zeigen ausstehende Bestätigungen. Bei ausgeschaltetem Schalter kann der bisherige Energieverbrauch sichtbar bleiben. Eine Summengruppe zeigt dann 0 W an. |
| Keine Quellen konfiguriert | Energie und Leistung | Ein oder aus | Für diese Messgröße sind der Gruppe keine Quellen zugeordnet. |
| Wartet auf neue Zählerstände | Energie | Ein | Alle Energiequellen sind verfügbar. Die Gruppe wartet auf Zählerstandsmeldungen zur Wiederaufnahme nach einem Ausfall oder zur Bestätigung eines möglichen Resets. |
| Energiehistorie wird übernommen | Energie | Ein oder aus | Die Gruppe importiert Verbrauchsdaten aus dem Recorder. Der Gruppen-Energiesensor ist während des Imports nicht verfügbar. |
| Kein Basis-Leistungswert verfügbar | Leistung einer Differenzgruppe | Ein oder aus | Keine Leistungsquelle des Basisgeräts liefert einen gültigen Messwert. Die Gruppenleistung ist auch bei ausgeschaltetem Schalter nicht verfügbar. |
| Messsensor inaktiv | Energie und Leistung | Ein oder aus | Für diese Messgröße sind Quellen konfiguriert. Der Gruppensensor ist inaktiv, etwa wenn seine Entität in Home Assistant deaktiviert ist. |

Die Details zeigen die Anzahl verfügbarer und konfigurierter Quellen sowie die Entitäts-IDs der Quellen mit fehlenden Messwerten oder ausstehenden Meldungen. Der Diagnosedownload enthält dieselben Statusangaben und verwendet für die Quellen neutrale Bezeichnungen.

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
