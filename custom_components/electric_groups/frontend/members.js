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

const millisecondsPerDay = 86_400_000;
const rollingPeriodDays = {
  last_24_hours: 1,
  last_7_days: 7,
  last_30_days: 30,
  last_365_days: 365,
};
const isoDatePattern = /^\d{4}-\d{2}-\d{2}$/;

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
      yesterday: "Yesterday",
      week: "This week",
      month: "This month",
      last_month: "Last month",
      year: "This calendar year",
      last_year: "Last calendar year",
      last_24_hours: "Last 24 hours",
      last_7_days: "Last 7 days",
      last_30_days: "Last 30 days",
      last_365_days: "Last 365 days",
      custom: "Custom range",
    },
    startDate: "Start date",
    endDate: "End date",
    datesRequired: "Choose a valid start and end date.",
    datesReversed: "The end date must be on or after the start date.",
    energyLoading: "Loading energy usage…",
    energyError: "Energy usage could not be loaded.",
    energyIncomplete: "Insufficient statistics",
    energyUnavailable: "No statistics available",
    membershipFrom: "From {date}",
    membershipUntil: "Through {date}",
    membershipEnd: "Until {date}",
    outsideMembership: "Outside membership",
    membershipEnergy: "Energy during membership",
    onlyPositiveEnergy: "Show only members with energy usage",
    noMatchingMembers: "No group members match the selected filters.",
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
    hideNamePrefixes: "Hide name prefixes",
    energyNote: "Group energy is calculated from changes in the meter readings.",
    deviationNote: "Deviation compares group energy with unrounded, confirmed meter readings. For a member with a start date, only the change since that start counts. The comparison uses the final reading at the end of membership.",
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
      yesterday: "Gestern",
      week: "Diese Woche",
      month: "Dieser Monat",
      last_month: "Letzter Monat",
      year: "Dieses Kalenderjahr",
      last_year: "Letztes Kalenderjahr",
      last_24_hours: "Letzte 24 Stunden",
      last_7_days: "Letzte 7 Tage",
      last_30_days: "Letzte 30 Tage",
      last_365_days: "Letzte 365 Tage",
      custom: "Benutzerdefiniert",
    },
    startDate: "Startdatum",
    endDate: "Enddatum",
    datesRequired: "Wähle ein gültiges Start- und Enddatum.",
    datesReversed: "Das Enddatum muss am oder nach dem Startdatum liegen.",
    energyLoading: "Energieverbrauch wird geladen …",
    energyError: "Der Energieverbrauch konnte nicht geladen werden.",
    energyIncomplete: "Zu wenige Statistikwerte",
    energyUnavailable: "Keine Statistikdaten verfügbar",
    membershipFrom: "Ab {date}",
    membershipUntil: "Bis einschließlich {date}",
    membershipEnd: "Bis {date}",
    outsideMembership: "Außerhalb der Mitgliedschaft",
    membershipEnergy: "Verbrauch während der Mitgliedschaft",
    onlyPositiveEnergy: "Nur Mitglieder mit Verbrauch",
    noMatchingMembers: "Keine Gruppenmitglieder passen zu den gewählten Filtern.",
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
    hideNamePrefixes: "Namenspräfixe ausblenden",
    energyNote: "Die Gruppenenergie ergibt sich aus den Änderungen der Zählerstände.",
    deviationNote: "Die Abweichung vergleicht die Gruppenenergie mit den ungerundeten, bestätigten Zählerständen. Bei einem Startdatum zählt nur die Änderung seit diesem Zeitpunkt. Nach dem Ende der Mitgliedschaft zählt der letzte Stand im Zeitfenster.",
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

/** Format an instant as an ISO date with the supplied time zone formatter. */
function calendarDate(instant, formatter) {
  const parts = formatter.formatToParts(instant);
  const { year, month, day } = Object.fromEntries(parts.map(({ type, value }) => [type, value]));
  return `${year}-${month}-${day}`;
}

/** Preview a preset's local dates while waiting for the server's readings. */
function presetDates(period, timeZone, now = new Date()) {
  if (period === "all") return ["", ""];

  let formatter;
  try {
    formatter = new Intl.DateTimeFormat("en", {
      timeZone, calendar: "iso8601", numberingSystem: "latn",
      year: "numeric", month: "2-digit", day: "2-digit",
    });
  } catch (error) {
    if (error instanceof RangeError) return ["", ""];
    throw error;
  }
  const today = calendarDate(now, formatter);
  const days = rollingPeriodDays[period];
  if (days) {
    const start = new Date(now.getTime() - days * millisecondsPerDay);
    return [calendarDate(start, formatter), today];
  }

  // Use UTC for arithmetic on the calendar date, independently of the browser's zone.
  const start = new Date(`${today}T00:00:00Z`);
  let lastDay = today;
  if (period === "yesterday") {
    start.setUTCDate(start.getUTCDate() - 1);
    lastDay = start.toISOString().slice(0, 10);
  } else if (period === "week") {
    const daysSinceMonday = (start.getUTCDay() + 6) % 7;
    start.setUTCDate(start.getUTCDate() - daysSinceMonday);
  } else if (period === "month") {
    start.setUTCDate(1);
  } else if (period === "last_month") {
    // Day zero is the last day of the preceding month.
    start.setUTCDate(0);
    lastDay = start.toISOString().slice(0, 10);
    start.setUTCDate(1);
  } else if (period === "year") {
    start.setUTCMonth(0, 1);
  } else if (period === "last_year") {
    start.setUTCMonth(0, 0);
    lastDay = start.toISOString().slice(0, 10);
    start.setUTCMonth(0, 1);
  }
  return [start.toISOString().slice(0, 10), lastDay];
}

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

/** Display the group's devices, live readings, and recorded energy with sorting and filters. */
class ElectricGroupsMembersPanel extends HTMLElement {
  #main;
  #title;
  #tables;
  #hass;
  #groupId;
  #request;
  #unsubscribe;
  #readings = [];
  #memberTables = [];
  #countEntityId;
  #activeFilter;
  #noActiveMembers;
  #energyFilter;
  #noMatchingMembers;
  #displayedStates;
  #unitConversions;
  #autoRefresh;
  #energyPeriod;
  #dateInputs;
  #customDates;
  #periodControls;
  #periodStatus;
  #periodRetry;
  #periodTimer;
  #limitEnergyDecimals;
  #onlyActive;
  #onlyPositiveEnergy;
  #sortBy;
  #hideNamePrefixes;
  #hiddenPrefixes = [];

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
        ha-card[hidden] { display: none; }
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
        .energy-period-select { flex-basis: 100%; }
        .energy-period-status { color: var(--secondary-text-color); font-size: .875rem; }
        .sort-by, .energy-period {
          display: inline-flex;
          flex-wrap: wrap;
          align-items: center;
          gap: .5rem;
          min-inline-size: 0;
          max-inline-size: 100%;
        }
        .sort-by select, .energy-period select, .energy-period input[type="date"] {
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

  /** Reload on user changes, apply live states, and reformat on locale changes. */
  set hass(hass) {
    const previous = this.#hass;
    this.#hass = hass;
    if (previous && previous.user?.id !== hass.user?.id) {
      this.#reloadOverview();
      return;
    }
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
      this.#reloadOverview();
    }
  }

  /** Clear cached selections and load the overview for the new group or user. */
  #reloadOverview() {
    this.#autoRefresh = undefined;
    this.#limitEnergyDecimals = undefined;
    this.#onlyActive = undefined;
    this.#onlyPositiveEnergy = undefined;
    this.#energyPeriod = undefined;
    this.#customDates = undefined;
    this.#sortBy = undefined;
    this.#hideNamePrefixes = undefined;
    this.#resetRequest();
    this.#load();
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
    this.#memberTables = [];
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

  /** Render readings and filterable member tables while keeping the controls mounted. */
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
    // Apply current prefix settings even if the displayed readings are paused.
    const prefixes = request.group?.name_prefixes ?? namePrefixes ?? [];
    this.#hiddenPrefixes = this.#hideNamePrefixes
      ? prefixes.map(normalizedNameParts).filter(({ length }) => length > 0)
        .sort((a, b) => b.length - a.length)
      : [];
    this.#syncPeriodEnergy(request);
    this.#tables.replaceChildren();
    this.#readings = [];
    this.#memberTables = [];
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
    }));
    for (const sensor of standalone) {
      sections.push({ id: sensor.entity_id, sensors: [sensor] });
    }
    const ordered = this.#orderedSections(sections, request);
    const membersTable = this.#appendSources(
      text.members,
      ordered.filter(({ device }) => device),
      text,
      { emptyText: standalone.length ? undefined : text.empty, filterMembers: true },
    );
    if (members.length && this.#countEntityId) {
      this.#noActiveMembers = membersTable.createTBody();
      this.#noActiveMembers.hidden = true;
      const cell = this.#noActiveMembers.insertRow().insertCell();
      cell.colSpan = membersTable.tHead.rows[0].cells.length;
      cell.textContent = text.noActiveMembers;
    }
    const orderedStandalone = ordered.flatMap(({ device, sensors }) => device ? [] : sensors);
    const active = orderedStandalone.filter(({ role }) => role !== "inactive");
    const inactive = orderedStandalone.filter(({ role }) => role === "inactive");
    if (active.length) {
      this.#appendSources(text.sensors, [{ sensors: active }], text, { filterMembers: true });
    }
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
        this.#updateMemberTables(this.#displayedStates);
      },
      false,
    );
    switches.append(this.#activeFilter);
    this.#main.append(switches);
  }

  /** Add the presets, date pickers, consumption filter, and period status messages. */
  #appendEnergyPeriod(text) {
    const controls = document.createElement("div");
    controls.className = "energy-period-controls";
    const label = document.createElement("label");
    label.className = "energy-period energy-period-select";
    const select = document.createElement("select");
    select.name = "energy_period";
    const saved = this.#energyPeriod ?? this.#readPreference("energy_period");
    this.#energyPeriod = Object.hasOwn(text.energyPeriods, saved) ? saved : "all";
    for (const [value, name] of Object.entries(text.energyPeriods)) {
      select.add(new Option(name, value));
    }
    select.value = this.#energyPeriod;
    label.append(text.energyPeriod, select);
    controls.append(label);

    const startInput = this.#appendDatePicker(controls, text.startDate, "start_date");
    const endInput = this.#appendDatePicker(controls, text.endDate, "end_date");
    this.#dateInputs = [startInput, endInput];
    const savedStart = this.#readPreference("energy_start_date");
    const savedEnd = this.#readPreference("energy_end_date");
    if (savedStart !== null || savedEnd !== null) {
      this.#customDates ??= [savedStart ?? "", savedEnd ?? ""];
    }
    if (this.#energyPeriod === "custom") {
      this.#showDates(this.#customDates ?? ["", ""]);
      this.#customDates = [startInput.value, endInput.value];
    } else {
      this.#showPresetDates();
    }
    select.addEventListener("change", () => {
      if (select.value === "custom") {
        if (this.#customDates) {
          this.#showDates(this.#customDates);
        } else if (this.#energyPeriod === "all") {
          this.#showPresetDates("today");
        }
      }
      this.#setEnergyPeriod(select.value);
    });
    for (const input of this.#dateInputs) {
      input.addEventListener("change", () => {
        select.value = "custom";
        this.#setEnergyPeriod("custom");
      });
    }

    this.#energyFilter = document.createElement("div");
    this.#onlyPositiveEnergy = this.#appendSwitch(
      this.#energyFilter, text.onlyPositiveEnergy, "only_positive_energy", this.#onlyPositiveEnergy,
      (checked) => {
        this.#onlyPositiveEnergy = checked;
        this.#updateMemberTables(this.#displayedStates);
      },
      false,
    );
    this.#noMatchingMembers = document.createElement("span");
    this.#noMatchingMembers.className = "energy-period-status";
    this.#noMatchingMembers.setAttribute("role", "status");
    this.#noMatchingMembers.textContent = text.noMatchingMembers;
    this.#noMatchingMembers.hidden = true;

    this.#periodStatus = document.createElement("span");
    this.#periodStatus.className = "energy-period-status";
    this.#periodStatus.setAttribute("role", "status");
    this.#periodRetry = document.createElement("button");
    this.#periodRetry.type = "button";
    this.#periodRetry.textContent = text.retry;
    this.#periodRetry.addEventListener("click", () => this.#refreshPeriodEnergy(this.#request));
    controls.append(this.#energyFilter, this.#periodStatus, this.#periodRetry,
      this.#noMatchingMembers);
    this.#periodControls = controls;
    this.#main.append(controls);
  }

  /** Append a labeled native date input and return it for period selection. */
  #appendDatePicker(controls, text, name) {
    const label = document.createElement("label");
    label.className = "energy-period";
    const input = document.createElement("input");
    input.type = "date";
    input.name = name;
    input.max = "9999-12-31";
    label.append(text, input);
    controls.append(label);
    return input;
  }

  /** Display both date boundaries in the pickers. */
  #showDates(dates) {
    const [startInput, endInput] = this.#dateInputs;
    [startInput.value, endInput.value] = dates;
  }

  /** Preview a preset's dates using Home Assistant's configured time zone. */
  #showPresetDates(period = this.#energyPeriod) {
    this.#showDates(presetDates(period, this.#hass.config?.time_zone ?? "UTC"));
  }

  /** Apply a period selection and remember the dates when the user sets a custom range. */
  #setEnergyPeriod(period) {
    this.#energyPeriod = period;
    if (period === "custom") {
      const [startInput, endInput] = this.#dateInputs;
      this.#customDates = [startInput.value, endInput.value];
      this.#savePreference("energy_start_date", startInput.value);
      this.#savePreference("energy_end_date", endInput.value);
    } else {
      this.#showPresetDates();
    }
    this.#savePreference("energy_period", period);
    this.#syncPeriodEnergy(this.#request, true);
    if (period === "all" && this.#sortBy === "energy") {
      this.#resortMembers();
    } else {
      this.#updateReadings();
    }
  }

  /** Request recorded consumption for restricted meters even in the live view. */
  #syncPeriodEnergy(request, resort = false) {
    const { group_entities: groupEntities, sensors } = request.displayedGroup;
    const previous = request.energy;
    const live = this.#energyPeriod === "all";
    const energySensors = sensors.filter(({ measurement }) => measurement === "energy");
    const energyIds = energySensors.filter(({ membership }) => !live || membership)
      .map(({ entity_id: id }) => id);
    if (!live && groupEntities?.energy) energyIds.push(groupEntities.energy);
    this.#periodControls.hidden = !energySensors.length && !groupEntities?.energy;
    request.recordedIds = new Set(energyIds);
    request.inactivePower = new Set(sensors.filter(({ measurement, membership }) =>
      measurement === "power" && membership?.active === false
    ).map(({ entity_id: id }) => id));
    const windows = JSON.stringify(energySensors.filter(({ membership }) => membership)
      .map(({ entity_id: id, membership }) => [id, membership]));
    const period = live ? "membership" : this.#energyPeriod;
    const query = { period };
    request.dateError = undefined;
    if (period === "custom") {
      const [startDate, endDate] = this.#customDates;
      if (!isoDatePattern.test(startDate) || !isoDatePattern.test(endDate)) {
        request.dateError = request.text.datesRequired;
      } else if (startDate > endDate) {
        request.dateError = request.text.datesReversed;
      }
      query.start_date = startDate;
      query.end_date = endDate;
    }
    this.#energyFilter.hidden = !energyIds.length || live;
    if (!energyIds.length || request.dateError) {
      clearTimeout(this.#periodTimer);
      request.energy = undefined;
      this.#updatePeriodStatus(request);
      return;
    }
    const meters = [...new Set(energyIds)].sort();
    const oldQuery = previous?.query;
    const cached = previous?.windows === windows && oldQuery?.period === period
      && oldQuery.start_date === query.start_date
      && oldQuery.end_date === query.end_date ? previous : undefined;
    if (cached?.meters.length === meters.length
        && meters.every((id, index) => id === cached.meters[index])) return;
    const values = new Map();
    for (const id of meters) {
      if (cached?.values.has(id)) values.set(id, cached.values.get(id));
    }
    request.energy = {
      query, meters, windows,
      resort: resort || cached?.resort || request.memberOrder === undefined,
      values, dates: cached?.dates,
    };
    this.#refreshPeriodEnergy(request);
  }

  /** Fetch and apply energy readings with their dates from a single server response. */
  async #refreshPeriodEnergy(request) {
    const energy = request?.energy;
    if (this.#request !== request || !energy || energy.pending) return;
    clearTimeout(this.#periodTimer);
    const pending = { initialLoad: energy.values.size < energy.meters.length };
    energy.pending = pending;
    energy.error = false;
    this.#updatePeriodStatus(request);

    let snapshot;
    try {
      snapshot = await this.#hass.callWS({
        type: "electric_groups/period_energy",
        group_id: this.#groupId,
        entity_ids: energy.meters,
        include_dates: true,
        ...energy.query,
      });
    } catch {
      snapshot = undefined;
    }
    if (this.#request !== request || request.energy !== energy || energy.pending !== pending) {
      return;
    }

    energy.pending = undefined;
    energy.error = snapshot === undefined;
    const resort = !energy.error && energy.resort && this.#sortBy === "energy";
    if (snapshot !== undefined) {
      const { readings, start_date: start, end_date: end } = snapshot;
      const datesChanged = start !== energy.dates?.[0] || end !== energy.dates?.[1];
      const keepLoaded = pending.initialLoad && !this.#autoRefresh;
      if (keepLoaded && energy.values.size && datesChanged) {
        // Keep the paused readings together with the dates they were fetched for.
        this.#updatePeriodStatus(request);
        return;
      }
      for (const id of energy.meters) {
        // A missing value in the response still represents a completed query.
        if (!keepLoaded || !energy.values.has(id)) energy.values.set(id, readings[id]);
      }
      if (datesChanged) {
        energy.dates = [start, end];
        if (this.#energyPeriod !== "custom" && this.#energyPeriod !== "all") {
          this.#showDates(energy.dates);
        }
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

  /** Announce invalid dates, a first load, or a retry after a failed query. */
  #updatePeriodStatus({ energy, text, dateError }) {
    this.#periodStatus.textContent = dateError ?? (energy?.error ? text.energyError
      : energy?.pending?.initialLoad ? text.energyLoading : "");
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
    this.#hideNamePrefixes = this.#appendSwitch(
      controls, text.hideNamePrefixes, "ignore_name_prefixes", this.#hideNamePrefixes,
      (checked) => {
        this.#hideNamePrefixes = checked;
        if (this.#sortBy === "name") {
          this.#resortMembers();
        } else {
          this.#showMembers(this.#request);
        }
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
  #orderedSections(sections, request) {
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
      ordered = this.#sortSections(sections);
    }
    request.memberOrder = ordered.map(({ id }) => id);
    return ordered;
  }

  /** Return the name for this panel's labels and name sort, keeping at least one name part. */
  #memberDisplayName(name) {
    if (!this.#hiddenPrefixes.length) return name;
    const parts = normalizedNameParts(name);
    let start = 0;
    while (true) {
      const prefix = this.#hiddenPrefixes.find((candidate) => (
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

  /** Rank by name or by descending converted reading, with missing readings last. */
  #sortSections(sections) {
    const byName = this.#sortBy === "name";
    const collator = new Intl.Collator(this.#hass.locale.language, {
      numeric: true, sensitivity: "base",
    });
    const ranked = sections.map((section) => {
      const name = section.device?.name ?? this.#sensorName(section.sensors[0]);
      return {
        section,
        name,
        key: byName ? this.#memberDisplayName(name) : name,
        value: byName ? undefined : this.#sumReadings(section.sensors, this.#sortBy),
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

  /** Sum available readings for a measurement, using the sensors that contribute to the group. */
  #sumReadings(sensors, kind) {
    const conversion = this.#unitConversions?.[kind];
    let total;
    for (const { entity_id: entityId, measurement, role } of sensors) {
      if (measurement !== kind || role === "inactive") continue;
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

  /** Append a switch, return its initial state, and persist changes for this user and group. */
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

  /** Build a user and group key, or the previous user-only key when groupId is null. */
  #preferenceKey(setting, groupId = this.#groupId) {
    const key = `electric_groups.members.${setting}.${this.#hass.user?.id ?? "default"}`;
    return groupId === null ? key : `${key}.${groupId}`;
  }

  /** Use the previous user-wide value until this group has its own setting. */
  #readPreference(setting) {
    try {
      return localStorage.getItem(this.#preferenceKey(setting))
        ?? localStorage.getItem(this.#preferenceKey(setting, null));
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

  /** Render readings and register rows for filtering when this is a member table. */
  #appendSources(title, sections, text, { emptyText, filterMembers = false } = {}) {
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
    const rows = [];
    for (const { device, sensors } of sections) {
      const body = table.createTBody();
      body.className = device ? "device-sensors" : "standalone-sensors";
      if (device) {
        const label = document.createElement("th");
        label.scope = "rowgroup";
        label.colSpan = columns.length;
        const link = this.#deviceLink(device);
        const member = { element: body, deviceId: device.id, sensors };
        if (filterMembers && this.#countEntityId) {
          const heading = document.createElement("div");
          heading.className = "device-heading";
          const countLabel = document.createElement("span");
          countLabel.className = "device-active-count";
          heading.append(link, countLabel);

          const issueLabel = document.createElement("span");
          issueLabel.className = "sensor-issue";
          issueLabel.setAttribute("role", "status");
          label.append(heading, issueLabel);
          member.countLabel = countLabel;
          member.issueLabel = issueLabel;
        } else {
          label.append(link);
        }
        const membership = sensors.find((sensor) => sensor.membership)?.membership;
        if (membership) {
          const dates = document.createElement("span");
          dates.className = "sensor-issue";
          const format = new Intl.DateTimeFormat(this.#hass.locale.language, {
            dateStyle: "medium", timeZone: "UTC",
          });
          const { start_date: start, start_time: from, end_date: end, end_time: until } = membership;
          const startLabel = start && [format.format(new Date(start)), from?.slice(0, 5)]
            .filter(Boolean).join(" ");
          const endLabel = end && [format.format(new Date(end)), until?.slice(0, 5)]
            .filter(Boolean).join(" ");
          dates.textContent = [
            start && text.membershipFrom.replace("{date}", startLabel),
            end && (until ? text.membershipEnd : text.membershipUntil).replace("{date}", endLabel),
          ].filter(Boolean).join(" · ");
          label.append(dates);
        }
        body.insertRow().append(label);
        if (filterMembers) rows.push(member);
      }
      for (const sensor of sensors) {
        const row = body.insertRow();
        this.#appendSensor(row, sensor, text, showEntityNames);
        if (filterMembers && !device) rows.push({ element: row, sensors: [sensor] });
      }
    }
    if (filterMembers) this.#memberTables.push({ card: table.closest("ha-card"), rows });
    return table;
  }

  /** Build an internal link to a device's standard Home Assistant page. */
  #deviceLink(device) {
    const link = document.createElement("a");
    link.href = `/config/devices/device/${encodeURIComponent(device.id)}`;
    link.textContent = this.#memberDisplayName(device.name);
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
    const { entity_id: entityId, registered, measurement, role, issue, membership } = sensor;
    const state = this.#displayedStates[entityId];
    const measurementName = text.measurements[measurement];
    const label = showEntityNames
      ? this.#memberDisplayName(this.#sensorName(sensor))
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
    if (issue || membership) {
      const issueLabel = document.createElement("span");
      issueLabel.className = "sensor-issue";
      issueLabel.textContent = issue ? text.issues[issue]
        : measurement === "energy" ? text.membershipEnergy
        : membership.active ? "" : text.outsideMembership;
      issueLabel.hidden = !issueLabel.textContent;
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

  /** Read the period total or live state, returning null when statistics cannot give a change. */
  #readingValue(entityId, measurement, conversion) {
    if (measurement === "energy" && this.#request?.recordedIds?.has(entityId)) {
      return this.#request?.energy?.values.get(entityId);
    }
    if (measurement === "power" && this.#request?.inactivePower?.has(entityId)) {
      return undefined;
    }
    return convertedReading(this.#displayedStates?.[entityId], conversion);
  }

  /** Update the readings and reapply member filters to the displayed snapshot. */
  #updateReadings(states, previousStates) {
    if (states) this.#displayedStates = states;
    const energy = this.#request?.energy;
    for (const { cell, entityId, measurement, conversion, unavailable } of this.#readings) {
      const recorded = measurement === "energy" && this.#request?.recordedIds?.has(entityId);
      if (previousStates && (recorded || previousStates[entityId] === states[entityId])) continue;
      const value = this.#readingValue(entityId, measurement, conversion);
      if (value === null) {
        cell.textContent = this.#request.text.energyIncomplete;
        continue;
      }
      if (value === undefined) {
        cell.textContent = recorded
          ? (energy?.values.has(entityId) ? this.#request.text.energyUnavailable : "—")
          : this.#request.inactivePower?.has(entityId) ? "—" : unavailable;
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
    this.#updateMemberTables(this.#displayedStates, previousStates);
  }

  /** Update member counts and apply the on/off and period consumption filters. */
  #updateMemberTables(states, previousStates) {
    if (!this.#activeFilter || !this.#request) return;
    const { energy, text } = this.#request;
    const entityId = this.#countEntityId;
    const state = states?.[entityId];
    if (previousStates && previousStates[entityId] === state) return;
    const counts = state?.attributes.active_device_counts;
    const issues = state?.attributes.device_detection_issues;
    this.#activeFilter.hidden = !counts || !this.#noActiveMembers;
    const activeOnly = this.#onlyActive && !this.#activeFilter.hidden;
    const positiveOnly = this.#onlyPositiveEnergy && !this.#energyFilter.hidden;
    let hasActiveMembers = false;
    let hasVisibleMembers = false;
    for (const { card, rows } of this.#memberTables) {
      let hasVisibleRows = false;
      for (const { element, deviceId, sensors, countLabel, issueLabel } of rows) {
        const count = counts?.[deviceId] ?? 0;
        const active = count > 0;
        if (countLabel) {
          const issue = text.detectionIssues[issues?.[deviceId]] ?? "";
          countLabel.textContent = text.activeCount.replace("{count}", String(count));
          countLabel.hidden = !counts || (!active && Boolean(issue));
          countLabel.toggleAttribute("data-active", active);
          issueLabel.textContent = issue;
          issueLabel.hidden = !issue;
          hasActiveMembers ||= active;
        }
        const visible = (!activeOnly || !deviceId || active)
          && (!positiveOnly || this.#sumReadings(sensors, "energy") > 0);
        element.hidden = !visible;
        hasVisibleRows ||= visible;
      }
      card.hidden = positiveOnly && !hasVisibleRows;
      hasVisibleMembers ||= hasVisibleRows;
    }
    if (this.#noActiveMembers) {
      this.#noActiveMembers.hidden = positiveOnly || !activeOnly || hasActiveMembers;
    }
    this.#noMatchingMembers.hidden = !positiveOnly || hasVisibleMembers || !energy
      || energy.error || energy.values.size < energy.meters.length;
  }
}

customElements.define("electric-groups-members-panel", ElectricGroupsMembersPanel);
