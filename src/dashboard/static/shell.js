/**
 * Session handling shared by every dashboard page:
 *  - any /api/ call answered with 401 sends the user to the login page,
 *  - the header shows who is signed in, with a Logout button.
 * Load this before any script that calls the API.
 *
 * Pages with a #storeSelector mount also get the store (GA4 property) selector; see below.
 */
(function () {
  function loginUrl() {
    return `/login?next=${encodeURIComponent(location.pathname + location.search)}`;
  }

  const nativeFetch = window.fetch.bind(window);
  window.fetch = async function (input, init) {
    const res = await nativeFetch(input, init);
    const url = typeof input === "string" ? input : (input && input.url) || "";
    if (res.status === 401 && url.startsWith("/api/") && !url.startsWith("/api/auth/")) {
      location.replace(loginUrl());
    }
    return res;
  };

  async function logout(button) {
    button.disabled = true;
    try {
      await nativeFetch("/api/auth/logout", { method: "POST" });
    } finally {
      location.replace("/login");
    }
  }

  function render(user) {
    const header = document.querySelector(".gmp-suite-header");
    if (!header || header.querySelector(".gmp-user")) return;

    const wrap = document.createElement("div");
    wrap.className = "gmp-user";

    const who = document.createElement("span");
    who.className = "gmp-user-name";
    who.textContent = user.name || user.email;
    who.title = user.email;

    const button = document.createElement("button");
    button.type = "button";
    button.className = "gmp-logout";
    button.innerHTML =
      '<span class="material-symbols-outlined" aria-hidden="true">logout</span><span>Logout</span>';
    button.addEventListener("click", () => logout(button));

    wrap.append(who, button);
    header.append(wrap);
  }

  window.KARTMAX_SESSION_READY = nativeFetch("/api/auth/me")
    .then(async (res) => {
      if (res.status === 401) {
        location.replace(loginUrl());
        return null;
      }
      if (!res.ok) return null;
      const data = await res.json();
      render(data.user);
      return data.user;
    })
    .catch(() => null);
})();

/**
 * Store (GA4 property) selector shared by the report pages.
 *
 * Renders a "Store" dropdown into #storeSelector, remembers the choice, and exposes:
 *   KartmaxStore.ready              Promise, resolved once the store list is loaded
 *   KartmaxStore.propertyId         currently selected property id (or null)
 *   KartmaxStore.current            { name, property_id, site_url } or null
 *   KartmaxStore.onChange(callback) called with the new store when the user switches
 * Only active stores (Site mappings) are offered.
 */
(function () {
  if (!document.getElementById("storeSelector")) return;

  const STORAGE_KEY = "kartmax_ga4_store";
  const listeners = [];
  const state = { stores: [], current: null };

  function remembered() {
    try {
      return localStorage.getItem(STORAGE_KEY);
    } catch {
      return null;
    }
  }

  function remember(propertyId) {
    try {
      localStorage.setItem(STORAGE_KEY, propertyId);
    } catch {
      /* private mode / quota: selection just won't persist */
    }
  }

  function pick(stores, defaultId) {
    const saved = remembered();
    return (
      stores.find((s) => s.property_id === saved) ||
      stores.find((s) => s.property_id === defaultId) ||
      stores[0] ||
      null
    );
  }

  function render(mount) {
    mount.innerHTML = "";
    const label = document.createElement("label");
    label.className = "store-selector-label";
    label.htmlFor = "storeSelect";
    label.innerHTML = '<span class="material-symbols-outlined" aria-hidden="true">storefront</span><span>Store</span>';

    const select = document.createElement("select");
    select.id = "storeSelect";
    select.className = "store-select";
    select.setAttribute("aria-label", "Store");

    if (!state.stores.length) {
      const option = document.createElement("option");
      option.textContent = "No active stores";
      select.append(option);
      select.disabled = true;
    }
    state.stores.forEach((store) => {
      const option = document.createElement("option");
      option.value = store.property_id;
      option.textContent = `${store.name} (${store.property_id})`;
      option.selected = state.current && store.property_id === state.current.property_id;
      select.append(option);
    });

    select.addEventListener("change", () => {
      const next = state.stores.find((s) => s.property_id === select.value);
      if (!next || (state.current && next.property_id === state.current.property_id)) return;
      state.current = next;
      remember(next.property_id);
      listeners.forEach((fn) => fn(next));
    });

    mount.append(label, select);
  }

  const api = {
    get propertyId() {
      return state.current ? state.current.property_id : null;
    },
    get current() {
      return state.current;
    },
    get stores() {
      return state.stores.slice();
    },
    onChange(callback) {
      listeners.push(callback);
    },
    /** Date bounds / default range for the selected store (null on error). */
    async fetchRange() {
      const params = new URLSearchParams();
      if (state.current) params.set("property_id", state.current.property_id);
      const res = await fetch(`/api/range?${params}`);
      return res.ok ? res.json() : null;
    },
  };

  api.ready = fetch("/api/stores")
    .then((res) => (res.ok ? res.json() : { stores: [] }))
    .then((data) => {
      state.stores = Array.isArray(data.stores) ? data.stores : [];
      state.current = pick(state.stores, data.default_property_id);
      if (state.current) remember(state.current.property_id);
      const mount = document.getElementById("storeSelector");
      if (mount) render(mount);
      return state.current;
    })
    .catch(() => null);

  window.KartmaxStore = api;
})();
