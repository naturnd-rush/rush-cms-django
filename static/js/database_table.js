/*
 * The table of a spreadsheet database's rows (Tabulator): the primary columns, and a
 * panel with the rest that opens when a row is clicked. Used by the database page,
 * where the panel also offers the "Something looks wrong?" form, and by the index
 * page's search results.
 *
 * Cell values come from the server sanitized (SummernoteTextCleaner), with search
 * matches wrapped in <mark>, so rendering them as HTML is safe.
 */
(function () {
  // On phones, show only the first primary column as a list; every other
  // column (remaining primary ones first) moves into the expandable panel.
  const mobileQuery = window.matchMedia("(max-width: 640px)");
  // The layout is picked once at load, so rebuild if the page crosses the breakpoint.
  mobileQuery.addEventListener("change", () => location.reload());

  // Chevron shown on each expandable row, styled after the RUSH site's (Chakra UI) accordions.
  const CHEVRON = '<svg class="row-chevron" viewBox="0 0 24 24" width="1.2em" height="1.2em" fill="none" ' +
    'stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">' +
    '<path d="m6 9 6 6 6-6"/></svg>';

  // Widest a column gets from fitting its data (users can still drag it wider), and
  // the narrowest it is squeezed to when the columns don't fit the table.
  const MAX_COLUMN_WIDTH = 450;
  const MIN_COLUMN_WIDTH = 100;

  // Sort by the text, ignoring HTML such as search <mark>s and links.
  function sortText(value) {
    return typeof value === "string" ? value.replace(/<[^>]*>/g, "") : String(value ?? "");
  }

  // ---- "Something looks wrong?": a link that opens a small form in the
  // panel, which posts a report to this page's report URL.
  const FLAG_ICON = '<svg viewBox="0 0 24 24" width="1em" height="1em" fill="none" stroke="currentColor" ' +
    'stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">' +
    '<path d="M4 22V4a1 1 0 0 1 .4-.8A6 6 0 0 1 8 2c3 0 5 2 7.33 2q2 0 3.67-.8a1 1 0 0 1 1 .1V15a1 1 0 0 1-.4.8 ' +
    'A6 6 0 0 1 16 17c-3 0-5-2-8-2a6 6 0 0 0-4 1.5"/></svg>';

  function el(tag, props = {}, ...children) {
    const node = Object.assign(document.createElement(tag), props);
    node.append(...children);
    return node;
  }

  function buildReport(rowData, report) {
    const box = el("div", { className: "row-report" });
    const toggle = el("button", { type: "button", className: "row-report-toggle", innerHTML: FLAG_ICON });
    toggle.append(" Something looks wrong?");

    const description = el("textarea", { name: "description", rows: 3, maxLength: 2000, required: true });
    const contact = el("input", { type: "text", name: "contact", maxLength: 255, autocomplete: "email" });
    // Hidden from people (and screen readers); bots that fill every field give themselves away.
    const honeypot = el("input", { type: "text", name: "website", tabIndex: -1, autocomplete: "off" });
    const submit = el("button", { type: "submit", className: "row-report-submit" }, "Send report");
    const cancel = el("button", { type: "button", className: "row-report-cancel" }, "Cancel");
    const status = el("p", { className: "row-report-status", role: "status" });
    const form = el("form", { className: "row-report-form", hidden: true, noValidate: true },
      el("p", { className: "row-report-heading" }, "Tell us what looks wrong with this entry."),
      el("label", {}, el("span", {}, "What looks wrong?"), description),
      el("label", {}, el("span", {}, "Email or phone (optional)"), contact),
      el("p", { className: "row-report-consent" }, report.consentText),
      el("label", { className: "row-report-trap", ariaHidden: "true" }, "Leave this empty", honeypot),
      el("div", { className: "row-report-actions" }, submit, cancel),
      status,
    );
    box.append(toggle, form);

    // Keys typed in the form belong to the form, not to Tabulator's shortcuts (e.g. Home/End).
    form.addEventListener("keydown", (e) => e.stopPropagation());

    toggle.addEventListener("click", () => {
      toggle.hidden = true;
      form.hidden = false;
      description.focus();
    });
    cancel.addEventListener("click", () => {
      form.hidden = true;
      toggle.hidden = false;
      status.textContent = "";
      toggle.focus();
    });

    form.addEventListener("submit", async (e) => {
      e.preventDefault();
      if (!description.value.trim()) {
        status.textContent = "Please describe what looks wrong.";
        status.dataset.state = "error";
        description.focus();
        return;
      }
      submit.disabled = cancel.disabled = true;
      status.textContent = "Sending…";
      delete status.dataset.state;
      try {
        const fields = new FormData();
        fields.append("row_index", rowData._index);
        fields.append("description", description.value);
        fields.append("contact", contact.value);
        fields.append("page_url", location.href);
        fields.append("website", honeypot.value);
        const response = await fetch(report.url, {
          method: "POST",
          headers: { "X-CSRFToken": report.csrfToken, Accept: "application/json" },
          body: fields,
        });
        const result = await response.json();
        if (!result || !Array.isArray(result.errors)) throw new Error();
        if (!result.ok) {
          status.textContent = result.errors.join(" ");
          status.dataset.state = "error";
          return;
        }
        box.replaceChildren(el("p", { className: "row-report-thanks", role: "status" },
          "Thanks for letting us know. We'll take a look."));
      } catch {
        status.textContent = "Your report couldn't be sent. Check your connection and try again.";
        status.dataset.state = "error";
      } finally {
        submit.disabled = cancel.disabled = false;
      }
    });
    return box;
  }

  /**
   * Build a table in `element`. Options: columns ({title, field, primary}), data (row
   * objects, each with "_index": its row in the file), report (the report form's
   * {url, csrfToken, consentText}, or null for no form), pagination and pageSize.
   */
  function createDatabaseTable(element, { columns, data, report = null, pagination = true, pageSize = 50 }) {
    const isMobile = mobileQuery.matches;
    const primaryColumns = columns.filter((c) => c.primary);
    const tableColumns = isMobile ? primaryColumns.slice(0, 1) : primaryColumns;
    const detailColumns = columns.filter((c) => !tableColumns.includes(c));

    // The expandable panel: the row's other columns, then the report form if there is one.
    // null if there is nothing to show.
    function buildDetail(rowData) {
      const fields = el("dl", { className: "row-detail-fields" });
      for (const c of detailColumns) {
        const value = rowData[c.field];
        if (value === undefined || value === "") continue;
        fields.append(el("dt", { textContent: c.title }), el("dd", { innerHTML: value }));
      }
      if (!fields.childElementCount && !report) return null;
      const panel = el("div", { className: "row-detail" });
      if (fields.childElementCount) panel.append(fields);
      if (report) panel.append(buildReport(rowData, report));
      return panel;
    }

    const table = new Tabulator(element, {
      data,
      columns: tableColumns.map((c, i) => ({
        title: c.title,
        field: c.field,
        // Cell values are sanitized server-side (SummernoteTextCleaner), so rendering HTML is safe.
        // Search matches come wrapped in <mark>. The first column also carries the expand
        // chevron, in its left padding.
        formatter: i === 0 ? (cell) => CHEVRON + (cell.getValue() ?? "") : "html",
        cssClass: i === 0 ? "row-toggle-cell" : undefined,
        // Each column fits its widest cell, up to this, so long text wraps instead of
        // making the column huge. maxInitialWidth rather than maxWidth so fitColumns()
        // below can still widen columns to fill the table.
        maxInitialWidth: isMobile ? undefined : MAX_COLUMN_WIDTH,
        headerWordWrap: true,
        // Render header text as plain text, never HTML.
        titleFormatter: (cell) => document.createTextNode(cell.getValue()),
        // Sort by the text, ignoring HTML such as search <mark>s and links.
        sorter: (a, b) => sortText(a).localeCompare(sortText(b), undefined, { numeric: true }),
      })),
      // Phones: share the width out. Otherwise fit the data (see fitColumns()).
      layout: isMobile ? "fitColumns" : "fitData",
      // Render every row on the page so expanded rows keep their real height.
      renderVertical: "basic",
      pagination,
      paginationSize: pageSize,
      paginationButtonCount: isMobile ? 3 : 5,
      movableColumns: !isMobile,
    });

    // Clicking a row toggles its panel.
    element.classList.add("has-row-detail");
    table.on("rowClick", (e, row) => {
      // Only the row itself toggles: clicks inside the expanded panel (e.g. to
      // select text) and on links leave it alone.
      if (e.target.closest(".row-detail, a")) return;
      const rowEl = row.getElement();
      const open = rowEl.querySelector(":scope > .row-detail");
      if (open) {
        open.remove();
        rowEl.classList.remove("row-expanded");
      } else {
        const panel = buildDetail(row.getData());
        if (!panel) return;
        rowEl.append(panel);
        rowEl.classList.add("row-expanded");
      }
    });

    // Fit the columns to their data: each as wide as its widest cell (on the current
    // page), up to MAX_COLUMN_WIDTH. Then make them fill the table exactly: share any
    // room left over between the columns in proportion to their widths, or, if they
    // are too wide, take the excess from them in proportion to how far each is above
    // MIN_COLUMN_WIDTH (their text wraps more). Only if they still don't fit at that
    // width does the table scroll sideways. Tabulator's fitData layout does the
    // first part when redrawn with force; it also re-measures row heights.
    let built = false;
    let fitting = false;
    function fitColumns() {
      if (isMobile || !built || fitting || !element.isConnected) return;
      fitting = true;
      try {
        table.redraw(true);
        const columns = table.getColumns().filter((c) => c.isVisible());
        const widths = columns.map((c) => c.getWidth());
        const total = widths.reduce((a, b) => a + b, 0);
        const room = element.querySelector(".tabulator-tableholder")?.clientWidth ?? 0;
        const gap = room - total;
        // How much each column grows (gap > 0) or shrinks (gap < 0), weighted by `weights`.
        const share = (amount, weights) => {
          const sum = weights.reduce((a, b) => a + b, 0);
          if (sum <= 0) return;
          let given = 0;
          const last = weights.findLastIndex((w) => w > 0);
          columns.forEach((column, i) => {
            if (!weights[i]) return;
            const part = i === last ? amount - given : Math.trunc((amount * weights[i]) / sum);
            given += part;
            column.setWidth(widths[i] + part);
          });
        };
        if (gap > 0) {
          share(gap, widths);
        } else if (gap < 0) {
          const slack = widths.map((w) => Math.max(0, w - MIN_COLUMN_WIDTH));
          const squeeze = Math.min(-gap, slack.reduce((a, b) => a + b, 0));
          if (squeeze > 0) share(-squeeze, slack);
        }
      } finally {
        fitting = false;
      }
    }

    // When to fit: once the table is built, again once the web fonts (wider than the
    // fallback font) have loaded, whenever its rows are replaced (a search), and
    // when the window is resized. Not on changing page, so columns don't jump about.
    table.on("tableBuilt", () => {
      built = true;
      fitColumns();
      document.fonts.ready.then(fitColumns);
    });
    table.on("dataProcessed", () => requestAnimationFrame(fitColumns));
    let resizeTimer;
    function onResize() {
      clearTimeout(resizeTimer);
      resizeTimer = setTimeout(fitColumns, 150);
    }
    window.addEventListener("resize", onResize);
    table.on("tableDestroyed", () => {
      built = false;
      window.removeEventListener("resize", onResize);
    });
    return table;
  }

  /**
   * For a search box's spinner: call the returned function when a request starts; it
   * returns a function to call when that request ends. The spinner only shows if the
   * newest request is still running after `delay` ms, so quick searches don't flicker.
   */
  function delayedSpinner(spinner, delay = 800) {
    let timer;
    let newest = 0;
    return () => {
      const id = ++newest;
      clearTimeout(timer);
      timer = setTimeout(() => (spinner.hidden = false), delay);
      return () => {
        if (id !== newest) return; // a newer request has taken over
        clearTimeout(timer);
        spinner.hidden = true;
      };
    };
  }

  window.createDatabaseTable = createDatabaseTable;
  window.delayedSpinner = delayedSpinner;
})();
