(function () {
  const SCAN_GAP_MS = 45;
  let buf = "";
  let last = 0;
  let queue = [];
  let working = false;
  const toast = document.getElementById("scan-toast");
  const input = document.getElementById("scan-barcode");
  const form = document.getElementById("scan-form");

  function mode() {
    const r = document.querySelector('input[name="mode"]:checked');
    return r ? r.value : "out";
  }

  function showToast(text, ok) {
    if (!toast) return;
    toast.textContent = text;
    toast.className = "scan-toast " + (ok ? "ok" : "err");
    toast.hidden = false;
    clearTimeout(showToast._t);
    showToast._t = setTimeout(function () { toast.hidden = true; }, 2500);
  }

  function updateQty(barcode, qty) {
    document.querySelectorAll("td[data-barcode]").forEach(function (td) {
      if ((td.getAttribute("data-barcode") || "") === barcode) {
        td.textContent = qty;
        td.classList.toggle("qty-warn", Number(qty) <= 0);
      }
    });
  }

  function bookQty() {
    const el = document.getElementById("scan-qty");
    const n = el ? parseInt(el.value, 10) : 1;
    return Number.isFinite(n) && n > 0 ? n : 1;
  }

  function book(code) {
    code = String(code || "").replace(/\s+/g, "").trim();
    if (code.length < 3) return;
    queue.push(code);
    pump();
  }

  function pump() {
    if (working || !queue.length) return;
    working = true;
    const code = queue.shift();
    if (input) input.value = code;
    fetch("/admin/lager/scan", {
      method: "POST",
      headers: {
        Accept: "application/json",
        "Content-Type": "application/json",
      },
        body: JSON.stringify({ barcode: code, mode: mode(), qty: bookQty() }),
    })
      .then(function (res) {
        return res.json().then(function (data) {
          return { res: res, data: data };
        });
      })
      .then(function (pack) {
        const data = pack.data || {};
        if (pack.res.status === 404 || data.error === "unknown") {
          window.location =
            "/admin/lager/waren?unknown=" +
            encodeURIComponent(data.barcode || code) +
            "&mode=" +
            encodeURIComponent(mode());
          return;
        }
        if (!pack.res.ok) {
          showToast(data.error || "Scan fehlgeschlagen", false);
          return;
        }
        updateQty(data.barcode, data.qty);
        const booked = data.booked || bookQty();
        const verb = data.kind === "in" ? "Rein" : "Raus";
        showToast(verb + " " + booked + "× " + data.name + " → " + data.qty + " Stück", true);
        if (data.kind === "in") {
          const el = document.getElementById("scan-qty");
          if (el) el.value = "1";
        }
      })
      .catch(function () {
        showToast("Netzwerkfehler beim Buchen", false);
      })
      .finally(function () {
        working = false;
        if (input) {
          input.value = "";
          input.focus();
        }
        pump();
      });
  }

  window.lagerBookBarcode = book;

  if (form) {
    form.addEventListener("submit", function (e) {
      e.preventDefault();
      book(input ? input.value : "");
    });
  }

  window.addEventListener(
    "keydown",
    function (e) {
      const now = Date.now();
      const gap = now - last;
      last = now;
      if (e.key === "Enter") {
        if (buf.length >= 3) {
          e.preventDefault();
          e.stopPropagation();
          const code = buf;
          buf = "";
          book(code);
        } else {
          buf = "";
        }
        return;
      }
      if (e.key.length !== 1 || e.ctrlKey || e.altKey || e.metaKey) return;
      if (gap > 80) buf = "";
      buf += e.key;
      if (gap <= SCAN_GAP_MS && buf.length >= 2) {
        const t = e.target;
        if (t && t.id !== "scan-barcode" && (t.tagName === "INPUT" || t.tagName === "TEXTAREA")) {
          e.preventDefault();
        }
      }
    },
    true
  );

  if (input) input.focus();
})();
