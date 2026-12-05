const messages = {
  en: {
    back: "Back to group device",
    base: "Base device",
    members: "Group members",
    sensors: "Sensors without a device",
    inactiveSensors: "Selected sensors excluded from the calculation",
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
        ul {
          background: var(--ha-card-background, var(--card-background-color, transparent));
          border: 1px solid var(--ha-card-border-color, var(--divider-color, transparent));
          border-radius: var(--ha-card-border-radius, 12px);
          list-style: none;
          margin: 0;
          padding: 0;
        }
        li + li { border-top: 1px solid var(--divider-color, transparent); }
        li > * { display: block; padding: .75rem 1rem; overflow-wrap: anywhere; }
        a, button { color: var(--link-text-color, var(--primary-color)); }
        button {
          background: none;
          border: 0;
          cursor: pointer;
          font: inherit;
          text-align: start;
          text-decoration: underline;
          width: 100%;
        }
      </style>
      <main></main>
    `;
    this.#main = root.querySelector("main");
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
      this.#request = undefined;
      this.#load();
    }
  }

  /** Fetch the members on navigation or retry and ignore superseded responses. */
  async #load() {
    if (!this.#hass || this.#groupId === undefined || this.#request) return;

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
      const group = await this.#hass.callWS({
        type: "electric_groups/members",
        group_id: this.#groupId,
      });
      if (this.#request === request) this.#showMembers(group, text);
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

  /** Render member links and distinguish configured sensors excluded from calculation. */
  #showMembers({ group, base, members, entities, inactive_entities = [] }, text) {
    const heading = document.createElement("h1");
    heading.textContent = group.name;
    this.#main.replaceChildren(this.#deviceLink(group, text.back), heading);

    if (base) this.#appendList(text.base, [this.#deviceLink(base)]);
    this.#appendList(
      text.members,
      members.map((device) => this.#deviceLink(device)),
      entities.length || inactive_entities.length ? undefined : text.empty,
    );
    this.#appendList(
      text.sensors,
      entities.map((id) => this.#sensorDetails(id)),
    );
    this.#appendList(
      text.inactiveSensors,
      inactive_entities.map((id) => this.#sensorDetails(id)),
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

    const list = document.createElement("ul");
    for (const item of items) {
      const row = document.createElement("li");
      row.append(item);
      list.append(row);
    }
    this.#main.append(heading, list);
  }

  /** Build an internal link to a device's standard Home Assistant page. */
  #deviceLink(device, label = device.name) {
    const link = document.createElement("a");
    link.href = `/config/devices/device/${encodeURIComponent(device.id)}`;
    link.textContent = label;
    return link;
  }

  /** Open more-info for a sensor with a state or show its entity ID. */
  #sensorDetails(entityId) {
    const state = this.#hass.states[entityId];
    const details = document.createElement(state ? "button" : "span");
    details.textContent = state?.attributes.friendly_name || entityId;
    if (state) {
      details.type = "button";
      details.addEventListener("click", () => {
        details.dispatchEvent(
          new CustomEvent("hass-more-info", {
            bubbles: true,
            composed: true,
            detail: { entityId },
          }),
        );
      });
    }
    return details;
  }
}

customElements.define("electric-groups-members-panel", ElectricGroupsMembersPanel);
