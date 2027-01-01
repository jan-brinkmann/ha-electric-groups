[Deutsche Dokumentation](README.de.md)

*Please leave a* :star: *if you find this integration useful!* :blush:

# Electric Groups

![Electric Groups](custom_components/electric_groups/brand/logo.png)

[![Listed in the Home Assistant Marketplace catalog](https://img.shields.io/badge/Marketplace-In%20catalog-2e7d32?logo=homeassistant&logoColor=white)](https://github.com/hacs/default/pull/15994#event-39314513595)
[![Reported Home Assistant installations](https://img.shields.io/badge/dynamic/json?url=https%3A%2F%2Fanalytics.home-assistant.io%2Fcustom_integrations.json&query=%24.electric_groups.total&label=usage&suffix=%20installs&logo=homeassistant&logoColor=white&cacheSeconds=15600)](https://analytics.home-assistant.io/integrations/)
[![Latest release](https://img.shields.io/github/v/release/jan-brinkmann/ha-electric-groups?label=release)](https://github.com/jan-brinkmann/ha-electric-groups/releases/latest)
![Commits since the latest release](https://img.shields.io/github/commits-since/jan-brinkmann/ha-electric-groups/latest)
[![Monthly commit activity](https://img.shields.io/github/commit-activity/m/jan-brinkmann/ha-electric-groups)](https://github.com/jan-brinkmann/ha-electric-groups/commits/main)
[![Marketplace validation status](https://img.shields.io/github/actions/workflow/status/jan-brinkmann/ha-electric-groups/validate.yml?branch=main&label=Validate&logo=github&logoColor=white)](https://github.com/jan-brinkmann/ha-electric-groups/actions/workflows/validate.yml)

Electric Groups combines energy consumption (kWh) and power draw (W) from different devices into groups in Home Assistant. Each group appears as a virtual device.

## Core features

- Add up energy consumption and current power draw from selected devices and individual sensors in **sum groups**.
- Limit each device's contribution to group energy, power and the active device count to a date range.
- Calculate the remaining consumption in **difference groups** by subtracting selected readings from the total measured by an upstream meter.
- Import or rebuild **energy history** from recorded statistics for the **Energy Dashboard**. This lets you combine consumption before and after a meter replacement.
- Compare live readings and energy use for preset or custom periods in the **members overview**. Sort members and filter them by energy use or on/off state.
- Turn a sum group's relays and lights on or off together with the optional **group switch**.
- Count **active devices** using relay and light states, assigned on/off entities, or power thresholds.
- Use **diagnostic sensors** to identify missing readings and energy deviations. After an outage, Electric Groups fills gaps in group energy history by interpolating between valid readings.

## Sum and difference groups

### Sum group

A **sum group** shows how much the selected devices use together. It adds up energy consumption in kWh and current power in W separately. For example, you can track the lights in a room as a group. If two lights use 0.1 kWh and 0.2 kWh over the same period, their combined consumption is 0.3 kWh. If they draw 15 W and 25 W at the same time, the power sensor shows 40 W.

#### Keeping energy history when pairing a meter again or replacing it

When you pair a meter again or replace it, a sum group can combine consumption from before and after the change into a single energy history. If both energy entities are still available for selection, select them when creating the group and enable **Import energy history**. The group imports the existing long-term statistics for both entities.

If the old meter becomes unavailable after the replacement, the group continues with readings from the new meter when **Require all entities** is off.

#### Example with Manual Energy Metering

After you pair a meter again or replace it, a new entity reports the readings. The old entity is gone from Home Assistant, but its long-term statistics are still available. You can use [Manual Energy Metering](https://github.com/jan-brinkmann/ha-manual-energy-metering#managing-meter-readings) to create a manual meter for the previous consumption.

1. Go to **Settings → Devices & services → Add integration → Manual Energy Metering**. Select **Export an Energy Dashboard meter**, find the old statistic ID and export the hourly readings as a CSV file in **kWh**.
2. Open the same dialog again and select **Import an exported CSV file**. Import the file as a new manual meter in the same Home Assistant instance.
3. In Electric Groups, create a sum group. Under **Energy sensors**, select the manual meter's sensor and the current energy sensor. If the meter also measures power, select its current power sensor under **Power sensors**.
4. Enable **Import energy history** and save the group. The group adds consumption reported by the new entity to the previous total. Use the group's energy sensor in the **Energy Dashboard** for the entire period.

Check for overlapping measurement periods before importing. The CSV export contains hourly readings and sets negative hourly consumption to zero. If the change took place partway through an hour, the CSV alone cannot establish the exact time of the change.

If your sum group already includes the previous consumption, you can replace the current entity at the next change and leave **Rebuild energy history** off. To rebuild the history later, include the energy sources for every period you want to reconstruct.

### Difference group

A **difference group** uses an upstream meter as its base and subtracts the readings of selected devices. The base meter needs to cover the devices you subtract for the result to represent the remaining devices. If the base meter also measures power, the group can calculate the remaining devices' current power in the same way.

For example, one smart plug measures total consumption on a power strip. Two more smart plugs on the strip measure a monitor and a computer individually. The upstream plug is the base device, and the other two are members of the difference group. If the base records 10 kWh and the monitor and computer use 3 kWh and 5 kWh over the same period, that leaves 2 kWh for the other devices on the strip.

## Installation

Requires Home Assistant 2026.11.2 or later.

<!-- ha-marketplace:exclude-start -->

### Through the Marketplace

Electric Groups is available in the Marketplace catalog. You can install it without connecting a GitHub account.

[![Open Electric Groups in the Home Assistant Marketplace](https://my.home-assistant.io/badges/marketplace_repository.svg)](https://my.home-assistant.io/redirect/marketplace_repository/?owner=jan-brinkmann&repository=ha-electric-groups&category=integration)

1. In Home Assistant, open **Settings → Marketplace** and search for **Electric Groups**.
2. Open **Electric Groups**, select **Install**, and confirm the installation. Restart Home Assistant if prompted.

If you previously added Electric Groups from a link, the Marketplace automatically switches to the catalog entry.

### Manual installation

1. Download a ZIP archive from the GitHub repository. Use **Releases → Source code (zip)** for a published version or **Code → Download ZIP** for the current repository contents. Extract the archive.
2. Open the Home Assistant configuration directory where `configuration.yaml` is located. On Home Assistant OS, this is usually `/config`. On Home Assistant Container, use the directory you mounted as `/config`. [Find the configuration directory](https://www.home-assistant.io/docs/configuration/#to-find-the-configuration-directory)
3. Copy the entire `custom_components/electric_groups` folder from the archive into the `custom_components` directory of your Home Assistant configuration. Create `custom_components` if it does not exist. From the configuration directory, you should now find `manifest.json` at `custom_components/electric_groups/manifest.json`.
4. Restart Home Assistant.

<!-- ha-marketplace:exclude-end -->

### Set up Electric Groups

If the Marketplace opens the setup dialog after installation, confirm setup there. Otherwise, go to **Settings → Devices & services → Add integration**, find **Electric Groups**, and confirm setup once.

## Create or edit a group

### Create a group

1. Open **Settings → Devices & services → Electric Groups** and select **Add sum group** or **Add difference group**.
2. Enter a **Group name** for the virtual device as it should appear in Home Assistant.
3. Choose the **Base device**.

   - For a sum group, this is optional. The group adds all enabled, compatible energy and power readings from the base device. Each sensor counts once, even if you also select it as a member.
   - For a difference group, select a base device with exactly one enabled, compatible energy sensor. The group gets a power sensor if the base device has at least one enabled, compatible power sensor.

4. Select the remaining devices and sensors. A difference group needs at least one member. A sum group can use the base device alone.

   - For a sum group, use **Devices**, **Energy sensors**, and **Power sensors** to choose which readings to add.
   - For a difference group, use **Devices to subtract**, **Energy sensors to subtract**, and **Power sensors to subtract** to choose which readings to subtract from the base device.

5. Enable **Import energy history** if you want to calculate the group's consumption history from the existing long-term statistics of the selected energy entities. The group's energy sensor can be added to the Energy Dashboard to display this history.
6. Enable **Show group sensors on the base device** if you want to see the group readings there. This option is off by default.
7. Confirm your selections. You can find the sensors on the group's device page.

When you enable this option, the group's energy and power also appear on the device page created by the base device's integration in Home Assistant. The additional sensors include the group name.

The additional **energy sensor** receives the group's existing history, including short-term and long-term statistics. This also applies to displays already enabled when you update the integration. Recorder must include both energy sensors. Home Assistant stores readings per entity. Electric Groups calculates group energy once and reuses the recorded values for the additional display. The additional **power sensor** starts recording when you enable the display.

Select only one of the two energy sensors for the group in the Energy Dashboard. Both represent the same consumption.

When you save a group, it includes all enabled, compatible sensors from each selected member device for the measurements the group calculates. If the device provides both a total and readings for individual channels, select the sensors you want individually to avoid double counting. The same sensor counts once even if you select it both ways.

A sum group sensor is unavailable if you select no entities for that measurement.

### Membership windows

Enable **Configure membership windows** when creating or editing a group. Add a row for each device you want to limit. Select a **Start date**, an **End date**, or both. Each date can include a time to the minute. A date without a time includes the whole day in Home Assistant’s time zone. Membership begins at the **Start time** and ends at the **End time**. For a meter replacement at 10:17, set the old meter’s end time and the new meter’s start time to 10:17.

Membership is unlimited by default, including for existing groups. Remove a row to clear the limit. The dates apply to all selected energy and power sensors on the device, including individually selected sensors. The base device and standalone sensors contribute throughout in both group types. When you make a member the base device, the group clears its previous window.

At the start of membership the group uses the current meter reading as its baseline. After membership ends the group retains the energy accumulated so far. Power and the active device count update automatically at both boundaries. **Require all entities** checks only the sources currently in their windows. The group switch uses the device selection.

Energy history imports, confirmed rebuilds and the members overview use recorded consumption statistics. When a boundary falls inside a five-minute interval, the integration uses retained meter readings for the part of the interval within membership. If these readings are missing, it uses the consumption between the available statistical observations inside the window.

You can add, edit or remove windows at any time. Saving preserves the recorded energy history. To apply the changes to past readings, enable **Rebuild energy history** when editing the group and confirm the rebuild. You can also do this later.

### Members overview

The configuration link under **Device info** on the group device page opens the members overview. The tables show group and sensor readings in kWh for energy and W for power, along with each sensor's role in the calculation and any notices about missing values or pending meter reports. The base device and sensors without a device have separate tables. Select a device name to open its page, or select **Energy** or **Power** beneath it to open the corresponding entity. The measurements under **Group readings** also link to their entities. For sensors without a device, select the sensor name.

Use **Energy period** to view the group's and its meters' energy for today, yesterday, this week, the current or previous month, the current or previous calendar year, or the last 24 hours, 7 days, 30 days, or 365 days. Calendar periods use Home Assistant's time zone, with weeks starting on Monday. Rolling periods count back in 24-hour days. The period applies to energy sorting as well.

Each preset fills **Start date** and **End date** with the corresponding dates. Edit either field or select **Custom range** to choose whole calendar days in Home Assistant's time zone, including the end date. Periods that reach today include the data available so far.

Your browser saves the period, dates, filters, sort order, and switches separately for each user and group. Previously shared settings serve as defaults for each group until you change them there.

When you select **Custom range** again, the browser restores the last dates you entered for that group. The default **Current meter readings** displays the group's current energy value and the reported meter readings of unrestricted devices. These readings can include consumption from before Home Assistant began recording.

For devices with a window, the default view shows the recorded energy used during membership. Selecting a period limits consumption to the overlap with the window. A period entirely outside the window shows 0 kWh. Current power appears only during membership.

Turn on **Show only members with energy usage** to show devices and standalone member sensors with more than 0 kWh in the selected period. For a device, the filter uses the unrounded sum of the available period readings from its contributing energy sensors. The switch is off by default and your browser remembers the setting.

Period readings use complete five-minute or hourly Recorder intervals inside the selected period. For rolling periods with a suitable opening value, both boundaries use the same resolution. When the opening value is missing, for example when recording began during the period, the overview measures consumption between the first and last recorded observations inside the period. An hourly rollup that copies a five-minute observation counts once. A single observation without an opening value shows **Insufficient statistics**. A period without any completed intervals shows **No statistics available**. With automatic updates enabled, the overview checks for new statistics every minute.

The **Update automatically** switch is on by default. Turn it off to freeze the displayed readings, period dates, on/off states, and notices. Turn it back on to see the latest values immediately.

The **Limit kWh to three decimal places** switch is on by default and rounds kWh readings in these tables as needed, with ties rounded away from zero. Your browser remembers both settings.

Use **Sort members by** to sort devices and standalone sensors by name, power, or energy. Power and energy sort highest first using the sum of each device's available readings that contribute to the group for that measurement. The base device appears above the other members. The page sorts on load, when you choose a sort order, or when you select **Sort again**. The chosen order applies to visible members during automatic updates. If updates are paused, sorting uses the readings you see.

**Hide name prefixes** affects only the members overview. For example, `MQTT Bathroom` appears as `Bathroom` and sorts under B when you sort by name. The switch is off by default. Edit the shared **Name prefixes** list under **Settings → Devices & services → Electric Groups → Configure**. Enter prefixes on separate lines or separate them with commas.

The defaults come from `custom_components/electric_groups/name_prefixes.txt`. Home Assistant reads changes to this file the next time it starts. An empty or missing file gives you an empty default list. You can enter your own prefixes or save an empty list in the configuration dialog.

The **Deviation** diagnostic sensor is disabled by default. You can enable it under **Settings → Devices & services → Entities**. Once enabled, it appears on the group device and as **Deviation (current)** in the members overview. It subtracts the confirmed meter readings, combined according to their roles, from the group’s current energy value. The calculation uses unrounded readings.

For a member with a start date, the comparison uses the change since the opening reading. After a meter reset, it uses the new meter reading. After membership ends, the comparison retains the final reading within the window. Deviation requires confirmed readings from all currently included energy meters.

Importing or rebuilding energy history also calculates historical deviations from the meters included in each interval. Intervals with missing readings have gaps. Recorder stores the results even if the diagnostic sensor is still disabled, provided Recorder includes the entity. A confirmed rebuild can replace existing deviation history.

### Group switch

The **Group switch** is disabled by default for new and existing sum groups. Find it under **Settings → Devices & services → Entities** using the **Disabled** filter. Turn on **Enabled** in its entity settings to show the group switch on the device page.

On a sum group's device page, the **Group switch** turns the member devices' enabled relays and lights on or off together. This includes member devices you selected through one of their energy or power sensors. The group switch remains unavailable in a meter-only group until a member provides a supported control entity.

By default, the group switch shows **On** as soon as at least one of its control entities is on. When creating or editing a sum group, enable **Require all controls to be on** to make the group switch show **On** only when they are all on.

### Active devices

The **Active devices** sensor appears on the group device page and in the members overview. By default, a member counts once when at least one of its own relays or lights is on. You can also add devices with a switch or light and no meter. On/off detection and the group switch apply only to the other members of the group. The member's window applies to every on/off detection method.

Each member's count appears next to its device name. Turn on **Show only active devices** to see members with a confirmed contribution to the total. The switch is off by default. Your browser remembers the setting.

Enable **Configure on/off detection** when creating or editing a group. You can choose one of these settings for each member.

- Under **On/off entities per device**, select the member and add entities that report `on` and `off` states, such as lights, switches, or binary helpers. For example, assign both bedside lamps' `light` entities to their metering plug to count 0, 1, or 2 as the lamps switch on and off.
- Under **Power thresholds**, use a power sensor from a selected device or an individually selected power entity on a member. For a light with a conventional motion detector, a 10 W threshold on the upstream meter counts the device once from exactly 10 W.

The members overview flags missing readings or states while the sensor continues to count confirmed on states. Clear both settings for a member to use its own relays or lights again.

### Edit or remove a group

Go to **Settings → Devices & services → Electric Groups** and open the menu next to the group. You can edit or remove the group there. When editing, you can change the name, selected devices and sensors, base device and display option. For a sum group, you can also remove the base device.

If a device you selected as a member gains compatible sensors, save the group again to include them. Leave **Rebuild energy history** off to continue from the group's current accumulated consumption. The first reading from a newly added meter then sets its starting point for future calculations.

### Rebuild energy history

When editing a sum or difference group, turn on **Rebuild energy history**. You can do this while adding or removing members. In the next dialog, confirm the deletion of the existing histories. The integration recalculates the readings from the recorded energy statistics of the selected sources. It replaces the histories and short-term and long-term statistics for group energy, deviation and the additional energy sensor on the base device when enabled. It uses those readings to set the starting point for live consumption. If no energy statistics are available, recording starts over.

## Energy and power

The **power sensor** shows current power in W. The **energy sensor** calculates consumption in kWh from changes in meter readings. Without a history import, the group starts at 0 kWh.

A difference group's energy sensor normally publishes an updated group value when the base meter reports a reading. The group value can temporarily decrease because the meters report at different times. This can happen when the member meters report their consumption sooner and their combined increase since the last published value exceeds the increase reported by the base meter.

Different starting meter readings can produce a deviation. A deviation can also change when a member reports before the base device does.

When you **import energy history**, the group combines previously recorded consumption data. For a meter without history, the first live reading sets its starting point. If you have limited which sensors Home Assistant records, make sure it also records the group's energy sensor.

## When devices are unavailable

Devices can become temporarily unavailable if a cloud service goes down or a wireless connection drops.

On each group's device page, look under **Configuration** for **Require all entities**. The setting is saved per group. The energy and power sensors each check their own sources.

- **On (default for new groups).** If an energy or power entity is unavailable, the corresponding group sensor is also shown as unavailable. After an outage, the energy sensor waits until all energy entities are available again and each has then reported a reading. A repeated report with the same meter value counts.
- **Off.** The group uses the available readings. When an energy meter reports again after an outage, the group tracks changes from its last confirmed reading. The other meters continue to contribute while a meter is awaiting confirmation. A sum group shows 0 W if all selected power sensors are unavailable. A difference group needs at least one available base power reading to show power.

For `total_increasing` meters, the integration keeps the last confirmed reading during dips of up to ten percent. A larger dip without a reported reset requires a rising reading that is still more than ten percent below the last confirmed reading. The deviation sensor shows as unavailable while confirmation is pending. With the switch on, the group energy sensor also shows as unavailable.

After an outage, the integration fills the gap by linearly interpolating between the group's last valid energy reading before the outage and its first valid reading after it. When the integration loads, it also fills previously recorded gaps if Recorder still has both readings. The interpolated values appear in the sensor's history and in the Energy Dashboard. Reopen an existing History view to see the backfilled values.

### Energy and power source status

Under **Diagnostic** on the group device page, **Energy source status** and **Power source status** show which readings are available to the group and why a group reading may be unavailable.

| Status | Measurement | Require all entities | Meaning |
| --- | --- | --- | --- |
| All sources available | Energy and power | On or off | Every currently included source has a valid reading. The group sensor is available. |
| All sources outside their membership windows | Energy and power | On or off | The sum group shows its accumulated energy and 0 W. |
| Measurement from some sources | Energy and power | Off | Only some sources contribute to the group value. The details show missing readings and pending confirmations. A difference group has at least one valid base power reading when it shows power. |
| Required sources missing | Energy and power | On | Only some sources have valid readings. The group sensor is unavailable because the group requires readings from every source. |
| No readings available | Energy and power | On or off | The group has at least one configured source for this measurement, and none currently has a usable reading. The details show any pending confirmations. With the switch off, the accumulated energy reading can remain available and a sum group shows 0 W. |
| No sources configured | Energy and power | On or off | The group has no sources configured for this measurement. |
| Waiting for new meter readings | Energy | On | All energy sources are available. The group is waiting for meter reports to resume after an outage or to confirm a possible reset. |
| Importing energy history | Energy | On or off | The group is importing consumption data from Recorder. The group energy sensor is unavailable during the import. |
| No base power reading available | Power in a difference group | On or off | None of the base device's power sources has a valid reading. Group power is unavailable even with the switch off. |
| Measurement sensor inactive | Energy and power | On or off | Sources are configured and the corresponding group sensor is inactive, for example when its entity is disabled in Home Assistant. |

Open either status to see the number of available and currently included sources and the entity IDs with missing readings, pending reports or expired or future membership windows. The diagnostics download includes the same status information and uses generic labels for the sources.

If all energy entities show valid readings again after an outage and some reports are still missing after one minute, the group appears under **Settings → Repairs**. After a restart, the wait begins once Home Assistant has finished starting and all energy entities are available again.

Open the issue to see which energy entities have yet to report and follow links to their associated devices. Select **Repair** to use the current meter readings and restore the group energy sensor. If you close the dialog, the energy sensor keeps waiting for reports. You can reopen the issue later.

## Example for the Energy Dashboard

For the power strip in the example above, the Energy Dashboard can use the individual sensors for the monitor and computer and the difference group's energy sensor for the remaining devices. Adding the upstream plug to the individual device totals would count the same consumption twice. If the meters report at different times, the difference group's reading can temporarily drop or go negative.

## License

This project is released under the [MIT License](LICENSE). In particular, the
license permits private and commercial use, modification, further development,
and redistribution. The copyright notice and license text must be retained in
copies or substantial portions of the software.

Parts of this project were created with the assistance of generative AI,
including OpenAI Codex, and subsequently reviewed and revised by a human. This
does not impose any additional restrictions beyond the MIT License.
