const plainNumber = new Intl.NumberFormat("en-US", {
  useGrouping: false,
  maximumSignificantDigits: 15,
});

const roundedEnergyNumber = new Intl.NumberFormat("en-US", {
  useGrouping: false,
  maximumFractionDigits: 3,
  roundingMode: "halfExpand",
});

const messages = {
  en: {
    back: "Back to group device",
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
    measurements: { energy: "Energy", power: "Power", deviation: "Deviation" },
    roles: {
      base: "Base reading",
      add: "Added",
      subtract: "Subtracted",
      inactive: "Excluded from calculation",
    },
    issues: { missing: "Reading unavailable", pending: "Awaiting a meter report" },
    empty: "No members are available in Home Assistant.",
    loading: "Loading group members…",
    notFound: "This group is no longer available.",
    error: "The group members could not be loaded.",
    retry: "Retry",
  },
  de: {
    back: "Zurück zum Gruppengerät",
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
    measurements: { energy: "Energie", power: "Leistung", deviation: "Abweichung" },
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
        h1 { font-size: 1.6rem; overflow-wrap: anywhere; }
        h2 { font-size: 1.15rem; margin: 1.25rem 0 .5rem; }
        .table-container {
          background: var(--ha-card-background, var(--card-background-color, transparent));
          border: 1px solid var(--ha-card-border-color, var(--divider-color, transparent));
          border-radius: var(--ha-card-border-radius, 12px);
          overflow-x: auto;
        }
        table { width: 100%; border-collapse: collapse; }
        th, td {
          padding: .6rem .75rem;
          text-align: start;
          vertical-align: top;
          overflow-wrap: anywhere;
        }
        tbody tr { border-top: 1px solid var(--divider-color, transparent); }
        th[scope="row"] { font-weight: 400; }
        .reading { text-align: end; font-variant-numeric: tabular-nums; }
        td.reading { white-space: nowrap; }
        .sensor-issue, .energy-note { color: var(--secondary-text-color); font-size: .875rem; }
        .sensor-issue { display: block; margin-block-start: .15rem; }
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
        @media (max-width: 600px) {
          th, td { padding-inline: .5rem; }
        }
        a, button { color: var(--link-text-color, var(--primary-color)); }
        button {
          background: none;
          border: 0;
          cursor: pointer;
          font: inherit;
          padding: 0;
          text-align: start;
          text-decoration: underline;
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

  /** Render group readings, deviation, and source tables with their device groupings. */
  #showMembers(
    {
      group,
      group_entities: groupEntities,
      unit_conversions: unitConversions,
      base,
      members,
      sensors,
    },
    text,
  ) {
    const focusedSwitch = this.shadowRoot.activeElement?.name;
    const back = document.createElement("button");
    back.type = "button";
    back.textContent = text.back;
    back.addEventListener("click", () => window.history.back());
    const heading = document.createElement("h1");
    heading.textContent = group.name;
    this.#main.replaceChildren(back, heading);
    this.#readings = [];
    this.#unitConversions = unitConversions;
    this.#appendReadingSwitches(text);

    if (groupEntities && Object.keys(groupEntities).length) {
      const table = this.#appendTable(
        text.groupValues, [text.measurement, text.reading], 1,
      );
      const body = table.createTBody();
      for (const [measurement, entityId] of Object.entries(groupEntities)) {
        const row = body.insertRow();
        const label = document.createElement("th");
        label.scope = "row";
        label.textContent = text.measurements[measurement];
        row.append(label);
        this.#appendReading(
          row,
          entityId,
          measurement === "deviation" ? "energy" : measurement,
          text.unavailable,
        );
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
      members.map((device) => ({ device, sensors: byDevice.get(device.id) })),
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

  /** Append a scrollable table and return it for the caller to populate. */
  #appendTable(title, columns, readingColumn) {
    const heading = document.createElement("h2");
    heading.textContent = title;
    const container = document.createElement("div");
    container.className = "table-container";
    const table = document.createElement("table");
    table.setAttribute("aria-label", title);
    const headers = table.createTHead().insertRow();
    columns.forEach((column, index) => {
      const cell = document.createElement("th");
      cell.scope = "col";
      cell.textContent = column;
      if (index === readingColumn) cell.className = "reading";
      headers.append(cell);
    });
    container.append(table);
    this.#main.append(heading, container);
    return table;
  }

  /** Append a source table with a row group for each device or standalone section. */
  #appendSources(title, sections, text, emptyText) {
    if (!sections.length && !emptyText) return;

    const columns = [text.entity, text.measurement, text.reading, text.calculation];
    const table = this.#appendTable(title, columns, 2);
    if (!sections.length) {
      const cell = table.createTBody().insertRow().insertCell();
      cell.colSpan = columns.length;
      cell.textContent = emptyText;
    }
    for (const { device, sensors } of sections) {
      const body = table.createTBody();
      if (device) {
        const label = document.createElement("th");
        label.scope = "rowgroup";
        label.colSpan = columns.length;
        label.append(this.#deviceLink(device));
        body.insertRow().append(label);
      }
      for (const sensor of sensors) {
        this.#appendSensor(body.insertRow(), sensor, text);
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

  /** Populate one sensor row with its link, reading, calculation role, and issue. */
  #appendSensor(
    row,
    { entity_id: entityId, name, registered, measurement, role, issue },
    text,
  ) {
    const state = this.#hass.states[entityId];
    const canOpen = state || registered;
    const label = document.createElement(canOpen ? "button" : "span");
    label.textContent = state?.attributes.friendly_name || name || entityId;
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
    row.insertCell().textContent = text.measurements[measurement];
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

  /** Register a live reading cell with the conversion for its measurement. */
  #appendReading(row, entityId, measurement, unavailable) {
    const cell = row.insertCell();
    cell.className = "reading";
    const conversion = this.#unitConversions?.[measurement];
    this.#readings.push({ cell, entityId, conversion, unavailable });
  }

  /** Apply new readings or reformat the displayed snapshot if states are omitted. */
  #updateReadings(states, previousStates) {
    for (const reading of this.#readings) {
      const { cell, entityId, conversion, unavailable } = reading;
      const state = states ? states[entityId] : reading.state;
      if (previousStates && previousStates[entityId] === state) continue;
      reading.state = state;

      const ratio = conversion?.ratios[state?.attributes.unit_of_measurement];
      const value = state?.state.trim() && Number(state.state) / ratio;
      if (!Number.isFinite(value)) {
        cell.textContent = unavailable;
        continue;
      }

      let displayValue = plainNumber.format(value);
      if (conversion.unit === "kWh" && this.#limitEnergyDecimals) {
        displayValue = roundedEnergyNumber.format(displayValue);
        if (displayValue === "-0") displayValue = "0";
      }
      cell.textContent = this.#hass.formatEntityState({
        // The converted reading has its own unit and precision.
        entity_id: "",
        state: displayValue,
        attributes: { unit_of_measurement: conversion.unit },
      });
    }
  }
}

customElements.define("electric-groups-members-panel", ElectricGroupsMembersPanel);
