const messages = {
  en: {
    back: "Back to group device",
    base: "Base device",
    members: "Group members",
    sensors: "Sensors without a device",
    inactiveSensors: "Selected sensors excluded from the calculation",
    measurements: { energy: "Energy", power: "Power" },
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
    base: "Basisgerät",
    members: "Gruppenmitglieder",
    sensors: "Sensoren ohne Gerät",
    inactiveSensors: "Ausgewählte Sensoren ohne Beitrag zur Berechnung",
    measurements: { energy: "Energie", power: "Leistung" },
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

/** Display a read-only list of the devices and sensors configured for a group. */
class ElectricGroupsMembersPanel extends HTMLElement {
  #main;
  #hass;
  #groupId;
  #request;
  #unsubscribe;

  /** Create the panel content and its theme-aware styles. */
  constructor() {
    super();
    const root = this.attachShadow({ mode: "open" });
    root.innerHTML = `
      <style>
        :host { display: block; color: var(--primary-text-color); }
        main { max-width: 44rem; margin: auto; padding: 1.25rem 1rem 2rem; }
        h1 { font-size: 1.6rem; overflow-wrap: anywhere; }
        h2 { font-size: 1.15rem; margin: 1.25rem 0 .5rem; }
        ul { list-style: none; margin: 0; padding: 0; }
        main > ul {
          background: var(--ha-card-background, var(--card-background-color, transparent));
          border: 1px solid var(--ha-card-border-color, var(--divider-color, transparent));
          border-radius: var(--ha-card-border-radius, 12px);
        }
        main > ul > li + li { border-top: 1px solid var(--divider-color, transparent); }
        main > ul > li { padding: .75rem 1rem; overflow-wrap: anywhere; }
        .device > a { font-weight: 600; }
        .device > ul { margin-block-start: .5rem; padding-inline-start: .75rem; }
        .device > ul > li + li { margin-block-start: .4rem; }
        .sensor {
          display: flex;
          flex-wrap: wrap;
          align-items: baseline;
          gap: .15rem .6rem;
        }
        .sensor-meta, .sensor-issue { font-size: .875rem; }
        .sensor-meta { color: var(--secondary-text-color); }
        .sensor-issue { font-weight: 600; }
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

  /** Receive Home Assistant's locale and authenticated WebSocket connection. */
  set hass(hass) {
    this.#hass = hass;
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

  /** Subscribe to overview updates and ignore events for superseded routes. */
  async #load() {
    if (!this.isConnected || !this.#hass || this.#groupId === undefined || this.#request) {
      return;
    }

    const language = this.#hass.locale.language.split("-")[0];
    const text = messages[language] ?? messages.en;
    const request = {};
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
          if (group) {
            this.#showMembers(group, text);
          } else {
            this.#showStatus(text.notFound);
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

  /** Announce the current status and offer a retry when a button label is provided. */
  #showStatus(text, retryLabel) {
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

  /** Render each sensor under its device or in a section for standalone sources. */
  #showMembers({ group, base, members, sensors }, text) {
    const back = document.createElement("button");
    back.type = "button";
    back.textContent = text.back;
    back.addEventListener("click", () => window.history.back());
    const heading = document.createElement("h1");
    heading.textContent = group.name;
    this.#main.replaceChildren(back, heading);

    const byDevice = new Map(members.map(({ id }) => [id, []]));
    if (base) byDevice.set(base.id, []);
    const standalone = [];
    for (const sensor of sensors) {
      (byDevice.get(sensor.device_id) ?? standalone).push(sensor);
    }

    if (base) {
      this.#appendList(text.base, [
        this.#deviceDetails(base, byDevice.get(base.id), text),
      ]);
    }
    this.#appendList(
      text.members,
      members.map((device) =>
        this.#deviceDetails(device, byDevice.get(device.id), text)
      ),
      standalone.length ? undefined : text.empty,
    );
    this.#appendList(
      text.sensors,
      standalone
        .filter(({ role }) => role !== "inactive")
        .map((sensor) => this.#sensorDetails(sensor, text)),
    );
    this.#appendList(
      text.inactiveSensors,
      standalone
        .filter(({ role }) => role === "inactive")
        .map((sensor) => this.#sensorDetails(sensor, text)),
    );
  }

  /** Append a titled section containing device links or sensor details. */
  #appendList(title, items, emptyText) {
    if (!items.length && !emptyText) return;

    const heading = document.createElement("h2");
    heading.textContent = title;
    if (!items.length) {
      const empty = document.createElement("p");
      empty.textContent = emptyText;
      this.#main.append(heading, empty);
      return;
    }

    this.#main.append(heading, this.#list(items));
  }

  /** Wrap the supplied rows in a semantic list. */
  #list(items) {
    const list = document.createElement("ul");
    for (const item of items) {
      const row = document.createElement("li");
      row.append(item);
      list.append(row);
    }
    return list;
  }

  /** Render a device link and indent its configured sensors beneath it. */
  #deviceDetails(device, sensors, text) {
    const details = document.createElement("div");
    details.className = "device";
    details.append(this.#deviceLink(device));
    if (sensors.length) {
      details.append(
        this.#list(sensors.map((sensor) => this.#sensorDetails(sensor, text))),
      );
    }
    return details;
  }

  /** Build an internal link to a device's standard Home Assistant page. */
  #deviceLink(device) {
    const link = document.createElement("a");
    link.href = `/config/devices/device/${encodeURIComponent(device.id)}`;
    link.textContent = device.name;
    return link;
  }

  /** Show the sensor's measurement, role and issue with a link to more-info. */
  #sensorDetails(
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

    const meta = document.createElement("span");
    meta.className = "sensor-meta";
    meta.textContent = `${text.measurements[measurement]} · ${text.roles[role]}`;
    const details = document.createElement("div");
    details.className = "sensor";
    details.append(label, meta);
    if (issue) {
      const issueLabel = document.createElement("span");
      issueLabel.className = "sensor-issue";
      issueLabel.textContent = text.issues[issue];
      details.append(issueLabel);
    }
    return details;
  }
}

customElements.define("electric-groups-members-panel", ElectricGroupsMembersPanel);
