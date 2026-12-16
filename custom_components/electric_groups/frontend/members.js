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
    energyPeriod: "Energy period",
    energyPeriods: {
      all: "Current meter readings",
      today: "Today",
      week: "This week",
      month: "This month",
      year: "This calendar year",
      last_24_hours: "Last 24 hours",
      last_7_days: "Last 7 days",
      last_30_days: "Last 30 days",
      last_365_days: "Last 365 days",
    },
    energyLoading: "Loading energy usage…",
    energyError: "Energy usage could not be loaded.",
    energyIncomplete: "No data at period start",
    energyUnavailable: "No statistics available",
    limitEnergyDecimals: "Limit kWh to three decimal places",
    onlyActive: "Show only active devices",
    activeCount: "{count} on",
    noActiveMembers: "No group members are counted as on.",
    sortBy: "Sort members by",
    sortOptions: {
      name: "Name (A–Z)",
      power: "Power (highest first)",
      energy: "Energy (highest first)",
    },
    sortAgain: "Sort again",
    ignoreNamePrefixes: "Ignore name prefixes",
    energyNote: "Group energy is calculated from changes in the meter readings.",
    deviationNote: "Deviation subtracts the latest confirmed meter readings, combined according to their roles, from the group's current energy reading. It uses unrounded readings.",
    measurements: {
      energy: "Energy", power: "Power", deviation: "Deviation (current)",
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
      unconfigured: "On/off state unknown. Configure on/off entities or a power threshold for this device in the group settings.",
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
    energyPeriod: "Zeitraum für den Energieverbrauch",
    energyPeriods: {
      all: "Aktuelle Zählerstände",
      today: "Heute",
      week: "Diese Woche",
      month: "Dieser Monat",
      year: "Dieses Kalenderjahr",
      last_24_hours: "Letzte 24 Stunden",
      last_7_days: "Letzte 7 Tage",
      last_30_days: "Letzte 30 Tage",
      last_365_days: "Letzte 365 Tage",
    },
    energyLoading: "Energieverbrauch wird geladen …",
    energyError: "Der Energieverbrauch konnte nicht geladen werden.",
    energyIncomplete: "Kein Anfangswert",
    energyUnavailable: "Keine Statistikdaten verfügbar",
    limitEnergyDecimals: "kWh auf drei Nachkommastellen begrenzen",
    onlyActive: "Nur eingeschaltete Geräte",
    activeCount: "{count} eingeschaltet",
    noActiveMembers: "Kein Gruppenmitglied zählt als eingeschaltet.",
    sortBy: "Mitglieder sortieren nach",
    sortOptions: {
      name: "Name (A–Z)",
      power: "Leistung (höchste zuerst)",
      energy: "Energieverbrauch (höchster zuerst)",
    },
    sortAgain: "Erneut sortieren",
    ignoreNamePrefixes: "Namenspräfixe ignorieren",
    energyNote: "Die Gruppenenergie ergibt sich aus den Änderungen der Zählerstände.",
    deviationNote: "Die Abweichung zieht die nach Rolle verrechneten zuletzt bestätigten Zählerstände vom aktuellen Energiewert der Gruppe ab. Die Berechnung verwendet ungerundete Werte.",
    measurements: {
      energy: "Energie", power: "Leistung", deviation: "Abweichung (aktuell)",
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
      unconfigured: "Einschaltzustand unbekannt. Lege in den Gruppeneinstellungen Ein/Aus-Entitäten oder eine Leistungsschwelle für dieses Gerät fest.",
      unavailable: "Einschaltzustand unbekannt. Messwert oder Schaltzustand fehlt.",
    },
    empty: "In Home Assistant sind keine Gruppenmitglieder verfügbar.",
    loading: "Gruppenmitglieder werden geladen …",
    notFound: "Diese Gruppe ist nicht mehr verfügbar.",
    error: "Die Gruppenmitglieder konnten nicht geladen werden.",
    retry: "Erneut versuchen",
  },
};

/** Return a finite reading in the table's unit, including unitless counts. */
function convertedReading(state, conversion) {
  const ratio = conversion ? conversion.ratios[state?.attributes.unit_of_measurement] : 1;
  if (!ratio || !state?.state.trim()) return undefined;
  const value = Number(state.state) / ratio;
  return Number.isFinite(value) ? value : undefined;
}

const namePartPattern = /[^\s_:./\p{Dash_Punctuation}]+/gu;

/** Use the same normalized casing as the prefix parser and split on common delimiters. */
function normalizedNameParts(name) {
  return name.normalize().toLowerCase().toUpperCase().match(namePartPattern) ?? [];
}

/** Return the original name after any leading prefixes, preserving its punctuation. */
function nameSortKey(name, prefixes) {
  if (!prefixes.length) return name;
  const parts = normalizedNameParts(name);
  let start = 0;
  while (true) {
    const prefix = prefixes.find((candidate) => (
      start + candidate.length < parts.length &&
      candidate.every((part, index) => part === parts[start + index])
    ));
    if (!prefix) break;
    start += prefix.length;
  }
  if (!start) return name;
  const originalParts = Array.from(name.matchAll(namePartPattern));
  return name.slice(originalParts[start].index);
}

/** Display the group's devices, live readings, and recorded energy in sortable tables. */
class ElectricGroupsMembersPanel extends HTMLElement {
  #main;
  #title;
  #tables;
  #hass;
  #groupId;
  #request;
  #unsubscribe;
  #readings = [];
  #memberDetection = [];
  #countEntityId;
  #activeFilter;
  #noActiveMembers;
  #displayedStates;
  #unitConversions;
  #autoRefresh;
  #energyPeriod;
  #periodControls;
  #periodStatus;
  #periodRetry;
  #periodTimer;
  #limitEnergyDecimals;
  #onlyActive;
  #sortBy;
  #ignoreNamePrefixes;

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
        .device-heading {
          display: flex;
          flex-wrap: wrap;
          align-items: baseline;
          justify-content: space-between;
          gap: .15rem .75rem;
        }
        .device-active-count {
          color: var(--secondary-text-color);
          font-size: .875rem;
          font-variant-numeric: tabular-nums;
          white-space: nowrap;
        }
        .device-active-count[data-active] {
          color: var(--primary-text-color);
          font-weight: var(--ha-font-weight-medium, 500);
        }
        .sensor-issue, .energy-note { color: var(--secondary-text-color); font-size: .875rem; }
        .sensor-issue { display: block; margin-block-start: .15rem; }
        .sensor-issue[hidden] { display: none; }
        .reading-switches { display: flex; flex-wrap: wrap; column-gap: 1.5rem; }
        .sort-controls, .energy-period-controls {
          display: flex;
          flex-wrap: wrap;
          align-items: center;
          gap: .25rem 1rem;
          margin-block-start: .5rem;
        }
        .energy-period-controls[hidden] { display: none; }
        .energy-period-status { color: var(--secondary-text-color); font-size: .875rem; }
        .sort-by, .energy-period {
          display: inline-flex;
          flex-wrap: wrap;
          align-items: center;
          gap: .5rem;
          min-inline-size: 0;
          max-inline-size: 100%;
        }
        .sort-by select, .energy-period select {
          max-inline-size: 100%;
          padding: .4rem .5rem;
          border: 1px solid var(--divider-color, var(--secondary-text-color));
          border-radius: .35rem;
          background: var(--card-background-color, var(--primary-background-color));
          color: inherit;
          font: inherit;
        }
        .sort-controls > button, .energy-period-controls > button { min-block-size: 2.5rem; }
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

  /** Release the subscription and energy refresh timer when leaving the panel. */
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

  /** Invalidate pending responses and cancel the subscription and refresh timer. */
  #resetRequest() {
    const unsubscribe = this.#unsubscribe;
    this.#request = undefined;
    this.#unsubscribe = undefined;
    clearTimeout(this.#periodTimer);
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
      this.#displayedStates = this.#hass.states;
      this.#showMembers(request);
    } else {
      this.#showStatus(text.notFound);
    }
  }

  /** Announce the current status and offer a retry when a button label is provided. */
  #showStatus(text, retryLabel) {
    this.#request.energy = undefined;
    clearTimeout(this.#periodTimer);
    this.#readings = [];
    this.#memberDetection = [];
    this.#countEntityId = undefined;
    this.#activeFilter = undefined;
    this.#noActiveMembers = undefined;
    this.#tables = undefined;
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

  /** Render readings and member counts in order while keeping the controls mounted. */
  #showMembers(request) {
    const { text } = request;
    const {
      group,
      group_type: groupType,
      group_entities: groupEntities,
      unit_conversions: unitConversions,
      name_prefixes: namePrefixes,
      base,
      members,
      sensors,
    } = request.displayedGroup;
    if (!this.#tables) this.#appendOverviewHeader(groupType, text);
    this.#title.data = group.name;
    this.#syncPeriodEnergy(request);
    this.#tables.replaceChildren();
    this.#readings = [];
    this.#memberDetection = [];
    this.#noActiveMembers = undefined;
    this.#countEntityId = groupEntities?.active_devices;
    this.#unitConversions = unitConversions;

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
        this.#appendReading(row, entityId, measurement, text.unavailable);
        row.insertCell().setAttribute("aria-hidden", "true");
      }
      if (groupEntities.energy || groupEntities.deviation) {
        const note = document.createElement("p");
        note.className = "energy-note";
        note.textContent = [
          groupEntities.energy && text.energyNote,
          groupEntities.deviation && text.deviationNote,
        ].filter(Boolean).join(" ");
        this.#tables.append(note);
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
    const sections = members.map((device) => ({
      id: device.id, device, sensors: byDevice.get(device.id),
      showDetection: Boolean(this.#countEntityId),
    }));
    for (const sensor of standalone) {
      sections.push({ id: sensor.entity_id, sensors: [sensor] });
    }
    // Apply current prefix settings even if the displayed readings are paused.
    const ordered = this.#orderedSections(
      sections, request, request.group?.name_prefixes ?? namePrefixes,
    );
    const membersTable = this.#appendSources(
      text.members,
      ordered.filter(({ device }) => device),
      text,
      standalone.length ? undefined : text.empty,
    );
    if (this.#memberDetection.length) {
      this.#noActiveMembers = membersTable.createTBody();
      this.#noActiveMembers.hidden = true;
      const cell = this.#noActiveMembers.insertRow().insertCell();
      cell.colSpan = membersTable.tHead.rows[0].cells.length;
      cell.textContent = text.noActiveMembers;
    }
    const orderedStandalone = ordered.flatMap(({ device, sensors }) => device ? [] : sensors);
    const active = orderedStandalone.filter(({ role }) => role !== "inactive");
    const inactive = orderedStandalone.filter(({ role }) => role === "inactive");
    if (active.length) this.#appendSources(text.sensors, [{ sensors: active }], text);
    if (inactive.length) {
      this.#appendSources(text.inactiveSensors, [{ sensors: inactive }], text);
    }
    this.#updateReadings(this.#displayedStates);
  }

  /** Mount the navigation and controls for the current group page. */
  #appendOverviewHeader(groupType, text) {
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
    this.#title = document.createTextNode("");
    heading.append(this.#title);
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
    this.#appendReadingSwitches(text);
    this.#appendEnergyPeriod(text);
    this.#appendSortControls(text);
    this.#tables = document.createElement("div");
    this.#main.append(this.#tables);
  }

  /** Add the live update, precision, and active-device controls above the tables. */
  #appendReadingSwitches(text) {
    const switches = document.createElement("div");
    switches.className = "reading-switches";
    this.#autoRefresh = this.#appendSwitch(
      switches, text.autoRefresh, "auto_refresh", this.#autoRefresh,
      (checked) => {
        this.#autoRefresh = checked;
        if (checked) {
          this.#resumeUpdates();
        } else {
          clearTimeout(this.#periodTimer);
          const energy = this.#request.energy;
          if (energy?.pending && !energy.pending.initialLoad) energy.pending = undefined;
        }
      },
    );
    this.#limitEnergyDecimals = this.#appendSwitch(
      switches, text.limitEnergyDecimals, "limit_energy_decimals", this.#limitEnergyDecimals,
      (checked) => {
        this.#limitEnergyDecimals = checked;
        this.#updateReadings();
      },
    );
    this.#activeFilter = document.createElement("div");
    this.#activeFilter.hidden = true;
    this.#onlyActive = this.#appendSwitch(
      this.#activeFilter, text.onlyActive, "only_active_devices", this.#onlyActive,
      (checked) => {
        this.#onlyActive = checked;
        this.#updateMemberDetection(this.#displayedStates);
      },
      false,
    );
    switches.append(this.#activeFilter);
    this.#main.append(switches);
  }

  /** Add the period selector and the status for its recorded energy readings. */
  #appendEnergyPeriod(text) {
    const controls = document.createElement("div");
    controls.className = "energy-period-controls";
    const label = document.createElement("label");
    label.className = "energy-period";
    const select = document.createElement("select");
    select.name = "energy_period";
    const saved = this.#energyPeriod ?? this.#readPreference("energy_period");
    this.#energyPeriod = Object.hasOwn(text.energyPeriods, saved) ? saved : "all";
    for (const [value, name] of Object.entries(text.energyPeriods)) {
      select.add(new Option(name, value));
    }
    select.value = this.#energyPeriod;
    select.addEventListener("change", () => {
      this.#energyPeriod = select.value;
      this.#savePreference("energy_period", select.value);
      this.#syncPeriodEnergy(this.#request, true);
      if (select.value === "all" && this.#sortBy === "energy") {
        this.#resortMembers();
      } else {
        this.#updateReadings();
      }
    });
    label.append(text.energyPeriod, select);

    this.#periodStatus = document.createElement("span");
    this.#periodStatus.className = "energy-period-status";
    this.#periodStatus.setAttribute("role", "status");
    this.#periodRetry = document.createElement("button");
    this.#periodRetry.type = "button";
    this.#periodRetry.textContent = text.retry;
    this.#periodRetry.addEventListener("click", () => this.#refreshPeriodEnergy(this.#request));
    controls.append(label, this.#periodStatus, this.#periodRetry);
    this.#periodControls = controls;
    this.#main.append(controls);
  }

  /** Load a fresh energy snapshot when the period or the displayed meters change. */
  #syncPeriodEnergy(request, resort = false) {
    const { group_entities: groupEntities, sensors } = request.displayedGroup;
    const energyIds = sensors.filter(({ measurement }) => measurement === "energy")
      .map(({ entity_id: id }) => id);
    if (groupEntities?.energy) energyIds.push(groupEntities.energy);
    this.#periodControls.hidden = !energyIds.length;
    const previous = request.energy;
    const period = this.#energyPeriod;
    if (!energyIds.length || period === "all") {
      clearTimeout(this.#periodTimer);
      request.energy = undefined;
      this.#updatePeriodStatus(request);
      return;
    }
    const meters = [...new Set(energyIds)].sort();
    const cached = previous?.period === period ? previous : undefined;
    if (cached?.meters.length === meters.length
        && meters.every((id, index) => id === cached.meters[index])) return;
    const values = new Map();
    for (const id of meters) {
      if (cached?.values.has(id)) values.set(id, cached.values.get(id));
    }
    request.energy = {
      period, meters,
      resort: resort || cached?.resort || request.memberOrder === undefined,
      values,
    };
    this.#refreshPeriodEnergy(request);
  }

  /** Fetch energy for the displayed meters and refresh it while live updates are enabled. */
  async #refreshPeriodEnergy(request) {
    const energy = request?.energy;
    if (this.#request !== request || !energy || energy.pending) return;
    clearTimeout(this.#periodTimer);
    const pending = { initialLoad: energy.values.size < energy.meters.length };
    energy.pending = pending;
    energy.error = false;
    this.#updatePeriodStatus(request);

    let values;
    try {
      values = await this.#hass.callWS({
        type: "electric_groups/period_energy",
        group_id: this.#groupId,
        entity_ids: energy.meters,
        period: energy.period,
      });
    } catch {
      values = undefined;
    }
    if (this.#request !== request || request.energy !== energy || energy.pending !== pending) {
      return;
    }

    energy.pending = undefined;
    energy.error = values === undefined;
    const resort = !energy.error && energy.resort && this.#sortBy === "energy";
    if (!energy.error) {
      const keepLoaded = pending.initialLoad && !this.#autoRefresh;
      for (const id of energy.meters) {
        // A missing value in the response still represents a completed query.
        if (!keepLoaded || !energy.values.has(id)) energy.values.set(id, values[id]);
      }
      energy.resort = false;
    }
    this.#updatePeriodStatus(request);
    if (resort) {
      this.#resortMembers();
    } else {
      this.#updateReadings();
    }
    if (this.#autoRefresh) {
      this.#periodTimer = setTimeout(() => this.#refreshPeriodEnergy(request), 60_000);
    }
  }

  /** Announce any meters' first load or offer a retry after a failed energy query. */
  #updatePeriodStatus({ energy, text }) {
    this.#periodStatus.textContent = energy?.error ? text.energyError
      : energy?.pending?.initialLoad ? text.energyLoading : "";
    this.#periodRetry.hidden = !energy?.error;
  }

  /** Add the sort selector, reapply button, and opt-in switch for name prefixes. */
  #appendSortControls(text) {
    const controls = document.createElement("div");
    controls.className = "sort-controls";
    const label = document.createElement("label");
    label.className = "sort-by";
    const select = document.createElement("select");
    const savedSort = this.#sortBy ?? this.#readPreference("sort_by");
    this.#sortBy = Object.hasOwn(text.sortOptions, savedSort) ? savedSort : "name";
    for (const [value, name] of Object.entries(text.sortOptions)) {
      select.add(new Option(name, value));
    }
    select.value = this.#sortBy;
    select.addEventListener("change", () => {
      this.#sortBy = select.value;
      this.#savePreference("sort_by", select.value);
      this.#resortMembers();
    });
    label.append(text.sortBy, select);

    const sortAgain = document.createElement("button");
    sortAgain.type = "button";
    sortAgain.textContent = text.sortAgain;
    sortAgain.addEventListener("click", () => this.#resortMembers());
    controls.append(label, sortAgain);
    this.#ignoreNamePrefixes = this.#appendSwitch(
      controls, text.ignoreNamePrefixes, "ignore_name_prefixes", this.#ignoreNamePrefixes,
      (checked) => {
        this.#ignoreNamePrefixes = checked;
        if (this.#sortBy === "name") this.#resortMembers();
      },
      false,
    );
    this.#main.append(controls);
  }

  /** Reorder the members using the readings currently shown on the page. */
  #resortMembers() {
    const request = this.#request;
    const energy = request.energy;
    if (this.#sortBy === "energy" && energy && energy.values.size < energy.meters.length) {
      energy.resort = true;
    }
    request.memberOrder = undefined;
    this.#showMembers(request);
  }

  /** Reuse the current order on live updates and append any newly seen members. */
  #orderedSections(sections, request, namePrefixes = []) {
    let ordered = [];
    if (request.memberOrder) {
      const byId = new Map(sections.map((section) => [section.id, section]));
      for (const id of request.memberOrder) {
        if (byId.has(id)) {
          ordered.push(byId.get(id));
          byId.delete(id);
        }
      }
      ordered = ordered.concat(Array.from(byId.values()));
    } else {
      ordered = this.#sortSections(sections, namePrefixes);
    }
    request.memberOrder = ordered.map(({ id }) => id);
    return ordered;
  }

  /** Rank by name or by descending converted reading, with missing readings last. */
  #sortSections(sections, namePrefixes) {
    const byName = this.#sortBy === "name";
    const prefixes = byName && this.#ignoreNamePrefixes
      ? namePrefixes.map(normalizedNameParts).filter(({ length }) => length > 0)
        .sort((a, b) => b.length - a.length)
      : [];
    const collator = new Intl.Collator(this.#hass.locale.language, {
      numeric: true, sensitivity: "base",
    });
    const ranked = sections.map((section) => {
      const name = section.device?.name ?? this.#sensorName(section.sensors[0]);
      return {
        section,
        name,
        key: nameSortKey(name, prefixes),
        value: byName ? undefined : this.#sortReading(section.sensors),
      };
    });
    ranked.sort((a, b) => {
      if (a.value !== b.value) {
        return (b.value ?? -Infinity) - (a.value ?? -Infinity);
      }
      return collator.compare(a.key, b.key) || collator.compare(a.name, b.name)
        || a.section.id.localeCompare(b.section.id);
    });
    return ranked.map(({ section }) => section);
  }

  /** Sum available readings of the selected measurement that contribute to the group. */
  #sortReading(sensors) {
    const conversion = this.#unitConversions?.[this.#sortBy];
    let total;
    for (const { entity_id: entityId, measurement, role } of sensors) {
      if (measurement !== this.#sortBy || role === "inactive") continue;
      const value = this.#readingValue(entityId, measurement, conversion);
      if (Number.isFinite(value)) total = (total ?? 0) + value;
    }
    return Number.isFinite(total) ? total : undefined;
  }

  /** Apply the latest overview, entity states, and selected period after a pause. */
  #resumeUpdates() {
    const request = this.#request;
    if (request.group !== request.displayedGroup) {
      this.#showOverview(request);
    } else {
      this.#updateReadings(this.#hass.states);
    }
    this.#refreshPeriodEnergy(request);
  }

  /** Append a switch, return its initial state, and persist changes for this browser user. */
  #appendSwitch(container, label, setting, checked, onChange, defaultChecked = true) {
    checked ??= (this.#readPreference(setting) ?? String(defaultChecked)) === "true";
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
      this.#savePreference(setting, String(checked));
      onChange(checked);
    });
    container.append(toggle);
    return checked;
  }

  /** Scope a browser preference to the signed-in Home Assistant user. */
  #preferenceKey(setting) {
    return `electric_groups.members.${setting}.${this.#hass.user?.id ?? "default"}`;
  }

  /** Read a stored browser preference, returning null when it is unavailable. */
  #readPreference(setting) {
    try {
      return localStorage.getItem(this.#preferenceKey(setting));
    } catch {
      return null;
    }
  }

  /** Save a browser preference when local storage is available. */
  #savePreference(setting, value) {
    try {
      localStorage.setItem(this.#preferenceKey(setting), value);
    } catch {
      // The current panel keeps the selection when storage is unavailable.
    }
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
    this.#tables.append(card);
    return table;
  }

  /** Render member detection details and sensor readings, returning the new table. */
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
    for (const { device, sensors, showDetection } of sections) {
      const body = table.createTBody();
      body.className = device ? "device-sensors" : "standalone-sensors";
      if (device) {
        const label = document.createElement("th");
        label.scope = "rowgroup";
        label.colSpan = columns.length;
        const link = this.#deviceLink(device);
        if (showDetection) {
          const heading = document.createElement("div");
          heading.className = "device-heading";
          const countLabel = document.createElement("span");
          countLabel.className = "device-active-count";
          heading.append(link, countLabel);

          const issueLabel = document.createElement("span");
          issueLabel.className = "sensor-issue";
          issueLabel.setAttribute("role", "status");
          label.append(heading, issueLabel);
          this.#memberDetection.push({ deviceId: device.id, body, countLabel, issueLabel, text });
        } else {
          label.append(link);
        }
        body.insertRow().append(label);
      }
      for (const sensor of sensors) {
        this.#appendSensor(body.insertRow(), sensor, text, showEntityNames);
      }
    }
    return table;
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

  /** Use the displayed snapshot's entity name with registry and ID fallbacks. */
  #sensorName({ entity_id: entityId, name }) {
    return this.#displayedStates[entityId]?.attributes.friendly_name || name || entityId;
  }

  /** Label device sensors by measurement and standalone sensors by entity name. */
  #appendSensor(row, sensor, text, showEntityNames) {
    const { entity_id: entityId, registered, measurement, role, issue } = sensor;
    const state = this.#displayedStates[entityId];
    const measurementName = text.measurements[measurement];
    const label = showEntityNames ? this.#sensorName(sensor) : measurementName;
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

  /** Register a reading cell and the display unit for its measurement. */
  #appendReading(row, entityId, measurement, unavailable) {
    const cell = row.insertCell();
    cell.className = "reading";
    const conversion = this.#unitConversions?.[measurement === "deviation" ? "energy" : measurement];
    this.#readings.push({ cell, entityId, measurement, conversion, unavailable });
  }

  /** Read the period total or live state, returning null when the period lacks a baseline. */
  #readingValue(entityId, measurement, conversion) {
    if (measurement === "energy" && this.#energyPeriod !== "all") {
      return this.#request?.energy?.values.get(entityId);
    }
    return convertedReading(this.#displayedStates?.[entityId], conversion);
  }

  /** Update the live snapshot and format the displayed live and recorded readings. */
  #updateReadings(states, previousStates) {
    if (states) this.#displayedStates = states;
    const energy = this.#request?.energy;
    for (const { cell, entityId, measurement, conversion, unavailable } of this.#readings) {
      const recorded = measurement === "energy" && this.#energyPeriod !== "all";
      if (previousStates && (recorded || previousStates[entityId] === states[entityId])) continue;
      const value = this.#readingValue(entityId, measurement, conversion);
      if (value === null) {
        cell.textContent = this.#request.text.energyIncomplete;
        continue;
      }
      if (value === undefined) {
        cell.textContent = recorded
          ? (energy?.values.has(entityId) ? this.#request.text.energyUnavailable : "—")
          : unavailable;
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
    this.#updateMemberDetection(this.#displayedStates, previousStates);
  }

  /** Update counts, detection notices, and filtering from the displayed sensor snapshot. */
  #updateMemberDetection(states, previousStates) {
    if (!this.#activeFilter) return;
    const entityId = this.#countEntityId;
    const state = states?.[entityId];
    if (previousStates && previousStates[entityId] === state) return;
    const counts = state?.attributes.active_device_counts;
    const issues = state?.attributes.device_detection_issues;
    this.#activeFilter.hidden = !counts || !this.#memberDetection.length;
    const filter = this.#onlyActive && !this.#activeFilter.hidden;
    let hasActiveMembers = false;
    for (const { deviceId, body, countLabel, issueLabel, text } of this.#memberDetection) {
      const count = counts?.[deviceId] ?? 0;
      const active = count > 0;
      const issue = text.detectionIssues[issues?.[deviceId]] ?? "";
      countLabel.textContent = text.activeCount.replace("{count}", String(count));
      countLabel.hidden = !counts || (!active && Boolean(issue));
      countLabel.toggleAttribute("data-active", active);
      issueLabel.textContent = issue;
      issueLabel.hidden = !issue;
      body.hidden = filter && !active;
      hasActiveMembers ||= active;
    }
    if (this.#noActiveMembers) {
      this.#noActiveMembers.hidden = !filter || hasActiveMembers;
    }
  }
}

customElements.define("electric-groups-members-panel", ElectricGroupsMembersPanel);
