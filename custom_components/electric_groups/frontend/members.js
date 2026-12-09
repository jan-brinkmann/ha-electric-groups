const plainNumber = new Intl.NumberFormat("en-US", {
  useGrouping: false,
  maximumSignificantDigits: 15,
});

const roundedEnergyNumber = new Intl.NumberFormat("en-US", {
  useGrouping: false,
  maximumFractionDigits: 3,
  roundingMode: "halfExpand",
});

const measurementIcons = {
  energy: "mdi:lightning-bolt",
  power: "mdi:flash",
  deviation: "mdi:scale-balance",
  active_devices: "mdi:power-plug",
};

const messages = {
  en: {
    back: "Back to group device",
    groupTypes: { sum: "Sum group", difference: "Difference group" },
    groupValues: "Group readings",
    base: "Base device",
    members: "Group members",
    sensors: "Sensors without a device",
    inactiveSensors: "Selected sensors excluded from the calculation",
    entity: "Entity",
    measurement: "Measurement",
    reading: "Reading",
    calculation: "Calculation",
    unavailable: "Unavailable",
    autoRefresh: "Update automatically",
    limitEnergyDecimals: "Limit kWh to three decimal places",
    energyNote: "Group energy is calculated from changes in the meter readings.",
    deviationNote: "Deviation is group energy minus the current meter readings combined according to their roles. It uses unrounded readings.",
    measurements: {
      energy: "Energy", power: "Power", deviation: "Deviation",
      active_devices: "Active devices",
    },
    roles: {
      base: "Base reading",
      add: "Added",
      subtract: "Subtracted",
      inactive: "Excluded from calculation",
    },
    issues: { missing: "Reading unavailable", pending: "Awaiting a meter report" },
    detectionIssues: {
      unconfigured: "On/off state unknown. Set a power threshold if this device measures power.",
      unavailable: "On/off state unknown. A power reading or switch state is unavailable.",
    },
    empty: "No members are available in Home Assistant.",
    loading: "Loading group members…",
    notFound: "This group is no longer available.",
    error: "The group members could not be loaded.",
    retry: "Retry",
  },
  de: {
    back: "Zurück zum Gruppengerät",
    groupTypes: { sum: "Summengruppe", difference: "Differenzgruppe" },
    groupValues: "Gruppenwerte",
    base: "Basisgerät",
    members: "Gruppenmitglieder",
    sensors: "Sensoren ohne Gerät",
    inactiveSensors: "Ausgewählte Sensoren ohne Beitrag zur Berechnung",
    entity: "Entität",
    measurement: "Messgröße",
    reading: "Messwert",
    calculation: "Berechnung",
    unavailable: "Nicht verfügbar",
    autoRefresh: "Automatisch aktualisieren",
    limitEnergyDecimals: "kWh auf drei Nachkommastellen begrenzen",
    energyNote: "Die Gruppenenergie ergibt sich aus den Änderungen der Zählerstände.",
    deviationNote: "Die Abweichung ist die Gruppenenergie abzüglich der nach Rolle verrechneten aktuellen Zählerstände. Die Berechnung verwendet ungerundete Werte.",
    measurements: {
      energy: "Energie", power: "Leistung", deviation: "Abweichung",
      active_devices: "Eingeschaltete Geräte",
    },
    roles: {
      base: "Basiswert",
      add: "Wird addiert",
      subtract: "Wird abgezogen",
      inactive: "Ohne Beitrag zur Berechnung",
    },
    issues: {
      missing: "Messwert fehlt",
      pending: "Zählerstandsmeldung steht aus",
    },
    detectionIssues: {
      unconfigured: "Einschaltzustand unbekannt. Wenn das Gerät Leistung misst, kannst du in der Gruppe eine Leistungsschwelle festlegen.",
      unavailable: "Einschaltzustand unbekannt. Messwert oder Schaltzustand fehlt.",
    },
    empty: "In Home Assistant sind keine Gruppenmitglieder verfügbar.",
    loading: "Gruppenmitglieder werden geladen …",
    notFound: "Diese Gruppe ist nicht mehr verfügbar.",
    error: "Die Gruppenmitglieder konnten nicht geladen werden.",
    retry: "Erneut versuchen",
  },
};

/** Display the group's configured devices, sensors, and live readings in tables. */
class ElectricGroupsMembersPanel extends HTMLElement {
  #main;
  #hass;
  #groupId;
  #request;
  #unsubscribe;
  #readings = [];
  #detectionWarnings = [];
  #countEntityId;
  #unitConversions;
  #autoRefresh;
  #limitEnergyDecimals;

  /** Create the panel content and its theme-aware styles. */
  constructor() {
    super();
    const root = this.attachShadow({ mode: "open" });
    root.innerHTML = `
      <style>
        :host { display: block; color: var(--primary-text-color); }
        main { max-width: 58rem; margin: auto; padding: 1.25rem 1rem 2rem; }
        .page-header {
          display: grid;
          grid-template-columns: auto minmax(0, 1fr);
          gap: 8px;
          margin-block-end: 28px;
        }
        .back-button {
          display: grid;
          place-items: center;
          align-self: start;
          inline-size: 48px;
          aspect-ratio: 1;
          margin-block-start: 18px;
          border-radius: 50%;
          color: inherit;
          text-decoration: none;
        }
        .back-button:hover { background: var(--secondary-background-color); }
        .back-button:focus-visible {
          outline: 2px solid var(--primary-color);
          outline-offset: 2px;
        }
        .back-button ha-icon { color: inherit; --mdc-icon-size: 24px; }
        .integration-name {
          margin-block-end: 8px;
          color: var(--primary-color);
          font-size: .78rem;
          font-weight: 800;
          letter-spacing: .12em;
          text-transform: uppercase;
        }
        h1 {
          display: flex;
          align-items: center;
          gap: .35em;
          margin: 0;
          font-size: clamp(2.2rem, 5vw, 3.35rem);
          font-weight: var(--ha-font-weight-medium, 500);
          line-height: 1.1;
          overflow-wrap: anywhere;
        }
        .group-symbol {
          flex: none;
          block-size: .75em;
          block-size: 1cap;
          aspect-ratio: 1;
          background: url("/electric_groups_static/group-symbols.png") no-repeat;
          /* A 160px crop of the 512px logo leaves 352px for the position offsets. */
          background-size: calc(100% * 512 / 160);
          background-position: calc(var(--symbol-x) * 100% / 352) calc(295 * 100% / 352);
          clip-path: ellipse(48% 50%);
        }
        .group-symbol[data-group-type="sum"] { --symbol-x: 48; }
        .group-symbol[data-group-type="difference"] { --symbol-x: 296; }
        ha-card { display: block; margin-block-start: 1rem; overflow: hidden; }
        ha-card:not(:defined) {
          background: var(--ha-card-background, var(--card-background-color, transparent));
          border: 1px solid var(--ha-card-border-color, var(--divider-color, transparent));
          border-radius: var(--ha-card-border-radius, 12px);
        }
        ha-card:not(:defined) h2 { font-size: 1.15rem; margin: 1rem; }
        .table-container { overflow-x: auto; }
        table { width: 100%; border-collapse: collapse; table-layout: fixed; }
        .reading-column { width: 33%; }
        .calculation-column { width: 28%; }
        th, td {
          padding: .6rem .75rem;
          text-align: start;
          vertical-align: top;
          overflow-wrap: anywhere;
        }
        tbody tr { border-top: 1px solid var(--divider-color, transparent); }
        th[scope="row"], th[scope="rowgroup"] { font-weight: 400; }
        .device-sensors th[scope="row"] { padding-inline-start: 1.5rem; }
        .standalone-sensors small {
          display: block;
          margin-inline-start: 1.75rem;
          color: var(--secondary-text-color);
        }
        .icon-label { display: inline-flex; align-items: center; gap: .5rem; max-width: 100%; }
        .icon-label ha-icon { flex: none; --mdc-icon-size: 1.25rem; }
        .reading { text-align: end; font-variant-numeric: tabular-nums; }
        .sensor-issue, .energy-note { color: var(--secondary-text-color); font-size: .875rem; }
        .sensor-issue { display: block; margin-block-start: .15rem; }
        .sensor-issue[hidden] { display: none; }
        .reading-switches { display: flex; flex-wrap: wrap; column-gap: 1.5rem; }
        .reading-switch {
          display: inline-flex;
          align-items: center;
          gap: .6rem;
          min-height: 2.5rem;
          color: inherit;
          text-decoration: none;
        }
        .switch-track {
          display: inline-grid;
          place-items: center start;
          flex: none;
          box-sizing: border-box;
          inline-size: 2.25rem;
          block-size: 1.25rem;
          padding: .15rem;
          border: 1px solid var(--secondary-text-color);
          border-radius: 1rem;
          color: var(--secondary-text-color);
        }
        .switch-track::before {
          content: "";
          inline-size: .8rem;
          block-size: .8rem;
          border-radius: 50%;
          background: currentColor;
        }
        .reading-switch[aria-checked="true"] .switch-track {
          background: var(--primary-color);
          border-color: var(--primary-color);
          color: var(--text-primary-color, white);
        }
        .reading-switch[aria-checked="true"] .switch-track::before { justify-self: end; }
        @media (forced-colors: active) {
          .switch-track::before { background: ButtonText; forced-color-adjust: none; }
        }
        @media (max-width: 760px) {
          .page-header { gap: 4px; }
          .back-button { inline-size: 44px; margin-block-start: 16px; }
        }
        @media (max-width: 600px) {
          .reading-column { width: 30%; }
          .calculation-column { width: 34%; }
          th, td { padding-inline: .5rem; }
          .device-sensors th[scope="row"] { padding-inline-start: 1rem; }
        }
        a, button, tbody button ha-icon {
          color: var(--link-text-color, var(--primary-color));
        }
        button {
          background: none;
          border: 0;
          cursor: pointer;
          font: inherit;
          padding: 0;
          text-align: start;
          text-decoration: underline;
        }
        tbody a, tbody button {
          color: inherit;
          text-decoration: none;
        }
      </style>
      <main></main>
    `;
    this.#main = root.querySelector("main");
  }

  /** Subscribe once Home Assistant has mounted the panel. */
  connectedCallback() {
    this.#load();
  }

  /** Release the current subscription when leaving the panel. */
  disconnectedCallback() {
    this.#resetRequest();
  }

  /** Apply new entity states while live updates are enabled and reformat on locale changes. */
  set hass(hass) {
    const previous = this.#hass;
    this.#hass = hass;
    const localeChanged = previous?.locale !== hass.locale;
    if (localeChanged || (this.#autoRefresh && previous?.states !== hass.states)) {
      this.#updateReadings(
        this.#autoRefresh ? hass.states : undefined,
        localeChanged ? undefined : previous?.states,
      );
    }
    this.#load();
  }

  /** Read the group ID from the path below the panel URL. */
  set route(route) {
    const groupId = /^\/([^/]+)\/?$/.exec(route.path)?.[1] ?? null;
    if (groupId !== this.#groupId) {
      this.#groupId = groupId;
      this.#resetRequest();
      this.#load();
    }
  }

  /** Invalidate pending responses and cancel an established subscription. */
  #resetRequest() {
    const unsubscribe = this.#unsubscribe;
    this.#request = undefined;
    this.#unsubscribe = undefined;
    unsubscribe?.().catch(() => {});
  }

  /** Subscribe to the current group's overview and retain its latest server snapshot. */
  async #load() {
    if (!this.isConnected || !this.#hass || this.#groupId === undefined || this.#request) {
      return;
    }

    const language = this.#hass.locale.language.split("-")[0];
    const text = messages[language] ?? messages.en;
    const request = { text };
    this.#request = request;
    if (this.#groupId === null) {
      this.#showStatus(text.notFound);
      return;
    }

    this.#showStatus(text.loading);
    try {
      const unsubscribe = await this.#hass.connection.subscribeMessage(
        (group) => {
          if (this.#request !== request) return;
          request.group = group;
          if (request.displayedGroup === undefined || this.#autoRefresh) {
            this.#showOverview(request);
          }
        },
        { type: "electric_groups/members", group_id: this.#groupId, subscribe: true },
      );
      if (this.#request !== request) {
        await unsubscribe();
        return;
      }
      this.#unsubscribe = unsubscribe;
    } catch (error) {
      if (this.#request !== request) return;
      if (error?.code === "not_found") {
        this.#showStatus(text.notFound);
      } else {
        this.#showStatus(text.error, text.retry);
      }
    }
  }

  /** Show the latest overview or report that the group is no longer available. */
  #showOverview(request) {
    const { group, text } = request;
    request.displayedGroup = group;
    if (group) {
      this.#showMembers(group, text);
    } else {
      this.#showStatus(text.notFound);
    }
  }

  /** Announce the current status and offer a retry when a button label is provided. */
  #showStatus(text, retryLabel) {
    this.#readings = [];
    this.#detectionWarnings = [];
    this.#countEntityId = undefined;
    const status = document.createElement("p");
    status.setAttribute("role", "status");
    status.textContent = text;
    this.#main.replaceChildren(status);
    if (retryLabel) {
      const retry = document.createElement("button");
      retry.type = "button";
      retry.textContent = retryLabel;
      retry.addEventListener("click", () => {
        this.#request = undefined;
        this.#load();
      });
      this.#main.append(retry);
    }
  }

  /** Render the page header with navigation, the group title, and linked readings below. */
  #showMembers(
    {
      group,
      group_type: groupType,
      group_entities: groupEntities,
      unit_conversions: unitConversions,
      base,
      members,
      sensors,
    },
    text,
  ) {
    const focusedSwitch = this.shadowRoot.activeElement?.name;
    const header = document.createElement("header");
    header.className = "page-header";
    const back = document.createElement("button");
    back.type = "button";
    back.className = "back-button";
    back.setAttribute("aria-label", text.back);
    back.title = text.back;
    back.append(this.#icon("mdi:arrow-left"));
    back.addEventListener("click", () => window.history.back());
    const title = document.createElement("div");
    const integrationName = document.createElement("div");
    integrationName.className = "integration-name";
    integrationName.textContent = "Electric Groups";
    const heading = document.createElement("h1");
    heading.textContent = group.name;
    if (groupType === "sum" || groupType === "difference") {
      const symbol = document.createElement("span");
      symbol.className = "group-symbol";
      symbol.dataset.groupType = groupType;
      symbol.setAttribute("role", "img");
      symbol.setAttribute("aria-label", text.groupTypes[groupType]);
      heading.append(symbol);
    }
    title.append(integrationName, heading);
    header.append(back, title);
    this.#main.replaceChildren(header);
    this.#readings = [];
    this.#detectionWarnings = [];
    this.#countEntityId = groupEntities?.active_devices;
    this.#unitConversions = unitConversions;
    this.#appendReadingSwitches(text);

    if (groupEntities && Object.keys(groupEntities).length) {
      const table = this.#appendTable(
        text.groupValues, [text.measurement, text.reading],
      );
      const body = table.createTBody();
      for (const [measurement, entityId] of Object.entries(groupEntities)) {
        const row = body.insertRow();
        this.#appendEntityHeader(
          row, entityId, measurement, text.measurements[measurement],
        );
        this.#appendReading(
          row,
          entityId,
          measurement === "deviation" ? "energy" : measurement,
          text.unavailable,
        );
        row.insertCell().setAttribute("aria-hidden", "true");
      }
      if (groupEntities.energy || groupEntities.deviation) {
        const note = document.createElement("p");
        note.className = "energy-note";
        note.textContent = [
          groupEntities.energy && text.energyNote,
          groupEntities.deviation && text.deviationNote,
        ].filter(Boolean).join(" ");
        this.#main.append(note);
      }
    }

    const byDevice = new Map(members.map(({ id }) => [id, []]));
    if (base) byDevice.set(base.id, []);
    const standalone = [];
    for (const sensor of sensors) {
      (byDevice.get(sensor.device_id) ?? standalone).push(sensor);
    }

    if (base) {
      this.#appendSources(
        text.base, [{ device: base, sensors: byDevice.get(base.id) }], text,
      );
    }
    this.#appendSources(
      text.members,
      members.map((device) => ({
        device,
        sensors: byDevice.get(device.id),
        showDetectionIssue: Boolean(this.#countEntityId),
      })),
      text,
      standalone.length ? undefined : text.empty,
    );
    const active = standalone.filter(({ role }) => role !== "inactive");
    const inactive = standalone.filter(({ role }) => role === "inactive");
    if (active.length) this.#appendSources(text.sensors, [{ sensors: active }], text);
    if (inactive.length) {
      this.#appendSources(text.inactiveSensors, [{ sensors: inactive }], text);
    }
    this.#updateReadings(this.#hass.states);
    if (focusedSwitch) {
      this.#main.querySelector(`.reading-switch[name="${focusedSwitch}"]`)?.focus();
    }
  }

  /** Add the live update and precision controls above the reading tables. */
  #appendReadingSwitches(text) {
    const switches = document.createElement("div");
    switches.className = "reading-switches";
    this.#autoRefresh = this.#appendSwitch(
      switches, text.autoRefresh, "auto_refresh", this.#autoRefresh,
      (checked) => {
        this.#autoRefresh = checked;
        if (checked) this.#resumeUpdates();
      },
    );
    this.#limitEnergyDecimals = this.#appendSwitch(
      switches, text.limitEnergyDecimals, "limit_energy_decimals", this.#limitEnergyDecimals,
      (checked) => {
        this.#limitEnergyDecimals = checked;
        this.#updateReadings();
      },
    );
    this.#main.append(switches);
  }

  /** Apply any overview and entity state changes received while updates were paused. */
  #resumeUpdates() {
    const request = this.#request;
    if (request.group !== request.displayedGroup) {
      this.#showOverview(request);
    } else {
      this.#updateReadings(this.#hass.states);
    }
  }

  /** Append a switch, return its initial state, and persist changes for this browser user. */
  #appendSwitch(container, label, setting, checked, onChange) {
    const userId = this.#hass.user?.id ?? "default";
    const storageKey = `electric_groups.members.${setting}.${userId}`;
    if (checked === undefined) {
      try {
        checked = localStorage.getItem(storageKey) !== "false";
      } catch {
        checked = true;
      }
    }

    const toggle = document.createElement("button");
    toggle.type = "button";
    toggle.className = "reading-switch";
    toggle.name = setting;
    toggle.setAttribute("role", "switch");
    toggle.setAttribute("aria-checked", String(checked));
    const track = document.createElement("span");
    track.className = "switch-track";
    toggle.append(track, label);
    toggle.addEventListener("click", () => {
      checked = !checked;
      toggle.setAttribute("aria-checked", String(checked));
      try {
        localStorage.setItem(storageKey, String(checked));
      } catch {
        // The current panel keeps the selection when storage is unavailable.
      }
      onChange(checked);
    });
    container.append(toggle);
    return checked;
  }

  /** Append a titled card, reserving calculation space even in the group readings table. */
  #appendTable(title, columns) {
    const card = document.createElement("ha-card");
    const heading = document.createElement("h2");
    heading.className = "card-header";
    heading.textContent = title;
    const container = document.createElement("div");
    container.className = "table-container";
    const table = document.createElement("table");
    table.setAttribute("aria-label", title);
    table.innerHTML = `
      <colgroup>
        <col>
        <col class="reading-column">
        <col class="calculation-column">
      </colgroup>
    `;
    const headers = table.createTHead().insertRow();
    columns.forEach((column, index) => {
      const cell = document.createElement("th");
      cell.scope = "col";
      cell.textContent = column;
      if (index === 1) cell.className = "reading";
      headers.append(cell);
    });
    if (columns.length === 2) headers.insertCell().setAttribute("aria-hidden", "true");
    container.append(table);
    card.append(heading, container);
    this.#main.append(card);
    return table;
  }

  /** Render sensor readings and reserve space for each member's detection notice. */
  #appendSources(title, sections, text, emptyText) {
    if (!sections.length && !emptyText) return;

    const showEntityNames = sections.some(({ device }) => !device);
    const firstColumn = showEntityNames ? text.entity : text.measurement;
    const columns = [firstColumn, text.reading, text.calculation];
    const table = this.#appendTable(title, columns);
    if (!sections.length) {
      const cell = table.createTBody().insertRow().insertCell();
      cell.colSpan = columns.length;
      cell.textContent = emptyText;
    }
    for (const { device, sensors, showDetectionIssue } of sections) {
      const body = table.createTBody();
      body.className = device ? "device-sensors" : "standalone-sensors";
      if (device) {
        const label = document.createElement("th");
        label.scope = "rowgroup";
        label.colSpan = columns.length;
        label.append(this.#deviceLink(device));
        if (showDetectionIssue) {
          const element = document.createElement("span");
          element.className = "sensor-issue";
          element.hidden = true;
          element.setAttribute("role", "status");
          label.append(element);
          this.#detectionWarnings.push({
            deviceId: device.id, element, messages: text.detectionIssues,
          });
        }
        body.insertRow().append(label);
      }
      for (const sensor of sensors) {
        this.#appendSensor(body.insertRow(), sensor, text, showEntityNames);
      }
    }
  }

  /** Build an internal link to a device's standard Home Assistant page. */
  #deviceLink(device) {
    const link = document.createElement("a");
    link.href = `/config/devices/device/${encodeURIComponent(device.id)}`;
    link.textContent = device.name;
    return link;
  }

  /** Create a decorative Home Assistant icon to accompany a visible label. */
  #icon(name) {
    const icon = document.createElement("ha-icon");
    icon.setAttribute("icon", name);
    icon.setAttribute("aria-hidden", "true");
    return icon;
  }

  /** Append and return a row header with a measurement icon and an optional details link. */
  #appendEntityHeader(row, entityId, measurement, name, canOpen = true) {
    const label = document.createElement(canOpen ? "button" : "span");
    label.className = "icon-label";
    label.append(this.#icon(measurementIcons[measurement]), name);
    label.title = entityId;
    if (canOpen) {
      label.type = "button";
      label.addEventListener("click", () => {
        label.dispatchEvent(
          new CustomEvent("hass-more-info", {
            bubbles: true,
            composed: true,
            detail: { entityId },
          }),
        );
      });
    }

    const entity = document.createElement("th");
    entity.scope = "row";
    entity.append(label);
    row.append(entity);
    return entity;
  }

  /** Label device sensors by measurement and standalone sensors by entity name. */
  #appendSensor(
    row,
    { entity_id: entityId, name, registered, measurement, role, issue },
    text,
    showEntityNames,
  ) {
    const state = this.#hass.states[entityId];
    const measurementName = text.measurements[measurement];
    const label = showEntityNames
      ? state?.attributes.friendly_name || name || entityId
      : measurementName;
    const header = this.#appendEntityHeader(
      row, entityId, measurement, label, Boolean(state || registered),
    );
    if (showEntityNames) {
      const kind = document.createElement("small");
      kind.textContent = measurementName;
      header.append(kind);
    }
    this.#appendReading(
      row, entityId, measurement, issue === "missing" ? "—" : text.unavailable,
    );
    const calculation = row.insertCell();
    calculation.textContent = text.roles[role];
    if (issue) {
      const issueLabel = document.createElement("span");
      issueLabel.className = "sensor-issue";
      issueLabel.textContent = text.issues[issue];
      calculation.append(issueLabel);
    }
  }

  /** Register a live reading cell and any unit conversion for its value. */
  #appendReading(row, entityId, measurement, unavailable) {
    const cell = row.insertCell();
    cell.className = "reading";
    const conversion = this.#unitConversions?.[measurement];
    this.#readings.push({ cell, entityId, conversion, unavailable });
  }

  /** Update readings and member notices, or reformat the paused snapshot. */
  #updateReadings(states, previousStates) {
    for (const reading of this.#readings) {
      const { cell, entityId, conversion, unavailable } = reading;
      const state = states ? states[entityId] : reading.state;
      if (previousStates && previousStates[entityId] === state) continue;
      reading.state = state;

      const ratio = conversion ? conversion.ratios[state?.attributes.unit_of_measurement] : 1;
      const value = state?.state.trim() && Number(state.state) / ratio;
      if (!Number.isFinite(value)) {
        cell.textContent = unavailable;
        continue;
      }

      let displayValue = plainNumber.format(value);
      if (conversion?.unit === "kWh" && this.#limitEnergyDecimals) {
        displayValue = roundedEnergyNumber.format(displayValue);
        if (displayValue === "-0") displayValue = "0";
      }
      cell.textContent = this.#hass.formatEntityState({
        // The converted reading has its own unit and precision.
        entity_id: "",
        state: displayValue,
        attributes: conversion ? { unit_of_measurement: conversion.unit } : {},
      });
    }
    if (states) this.#updateDetectionWarnings(states, previousStates);
  }

  /** Show the count sensor's current detection issues next to the affected members. */
  #updateDetectionWarnings(states, previousStates) {
    const entityId = this.#countEntityId;
    if (!entityId) return;
    const state = states[entityId];
    if (previousStates && previousStates[entityId] === state) return;
    const issues = state?.attributes.device_detection_issues;
    for (const { deviceId, element, messages } of this.#detectionWarnings) {
      const message = messages[issues?.[deviceId]] ?? "";
      element.textContent = message;
      element.hidden = !message;
    }
  }
}

customElements.define("electric-groups-members-panel", ElectricGroupsMembersPanel);
