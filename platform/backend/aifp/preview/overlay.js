(() => {
  const P = __DATA__;
  if (!P || window.__aifpOverlay) return;
  window.__aifpOverlay = true;
  const css = `
#aifp-p{position:fixed;right:16px;bottom:16px;z-index:2147483646;width:320px;max-width:calc(100vw - 32px);
font:13px/1.4 system-ui,-apple-system,Segoe UI,Roboto,sans-serif;color:#1e1b4b;background:#fff;
border:1px solid #e0e7ff;border-radius:12px;box-shadow:0 10px 30px rgba(30,27,75,.18);overflow:hidden}
#aifp-p .head{display:flex;align-items:center;gap:8px;width:100%;padding:10px 12px;border:0;margin:0;
background:#eef2ff;color:inherit;font:inherit;text-align:left;cursor:pointer}
#aifp-p .head:focus-visible{outline:2px solid #4f46e5;outline-offset:-2px}
#aifp-p .head b{flex:1}
#aifp-p.min{width:auto}
#aifp-p .bar{height:4px;background:#e0e7ff}#aifp-p .bar i{display:block;height:100%;background:#4f46e5}
#aifp-p ul{list-style:none;margin:0;padding:6px 0;max-height:260px;overflow:auto}
#aifp-p li{display:flex;gap:8px;align-items:flex-start;padding:5px 12px}
#aifp-p li small{display:block;color:#6366f1}
#aifp-p .dot{flex:none;width:12px;height:12px;margin-top:3px;border-radius:50%;border:2px solid #c7d2fe}
#aifp-p .spin{border-color:#4f46e5 #c7d2fe #c7d2fe #c7d2fe;animation:aifp-r .8s linear infinite}
#aifp-p.min ul,#aifp-p.min .note{display:none}
#aifp-p .note{padding:6px 12px 10px;color:#6b7280;font-size:12px}
#aifp-t{position:fixed;left:50%;top:16px;transform:translateX(-50%);z-index:2147483647;display:flex;gap:8px;
align-items:center;padding:10px 14px;border-radius:10px;background:#1e1b4b;color:#fff;
font:13px/1.4 system-ui,sans-serif;box-shadow:0 10px 30px rgba(0,0,0,.25);opacity:0;transition:opacity .2s}
#aifp-t.on{opacity:1}#aifp-t .dot{width:12px;height:12px;border-radius:50%;border:2px solid #a5b4fc;
border-top-color:#fff;animation:aifp-r .8s linear infinite}
@keyframes aifp-r{to{transform:rotate(360deg)}}`;
  const el = (tag, cls, text) => {
    const n = document.createElement(tag);
    if (cls) n.className = cls;
    if (text != null) n.textContent = text;
    return n;
  };
  const mount = () => {
    const style = el("style"); style.textContent = css; document.head.appendChild(style);
    const box = el("div"); box.id = "aifp-p";
    // Collapsed by default: a small pill in the corner never covers the application's own
    // controls. A person opens it, and that choice holds for the tab's session.
    let open = false;
    try { open = sessionStorage.getItem("aifp-preview-panel") === "open"; } catch {}
    const head = el("button", "head"); head.type = "button";
    head.appendChild(el("span", "dot spin"));
    head.appendChild(el("b", null, `Building \u00b7 ${P.done} of ${P.total} tasks done`));
    head.appendChild(el("span", null, ""));
    const show = (value) => {
      open = value;
      box.classList.toggle("min", !open);
      head.setAttribute("aria-expanded", String(open));
      head.lastChild.textContent = open ? "\u2013" : "+";
      try { sessionStorage.setItem("aifp-preview-panel", open ? "open" : "closed"); } catch {}
    };
    head.onclick = () => show(!open);
    box.appendChild(head);
    const bar = el("div", "bar"); const fill = el("i");
    fill.style.width = `${P.total ? Math.round((100 * P.done) / P.total) : 0}%`;
    bar.appendChild(fill); box.appendChild(bar);
    const list = el("ul");
    for (const item of P.items) {
      const li = el("li"); li.appendChild(el("span", item.active ? "dot spin" : "dot"));
      const t = el("div", null, item.title); t.appendChild(el("small", null, `${item.area} \u00b7 ${item.active ? "being developed" : "waiting"}`));
      li.appendChild(t); list.appendChild(li);
    }
    if (P.more) list.appendChild(el("li", null, `and ${P.more} more`));
    box.appendChild(list);
    box.appendChild(el("div", "note", `A preview of run #${P.run_no} while it builds. Parts not listed are ready to try; stop and start the preview again to see newer work.`));
    show(open);
    document.body.appendChild(box);
  };
  let toastTimer = 0;
  const toast = () => {
    let t = document.getElementById("aifp-t");
    if (!t) { t = el("div"); t.id = "aifp-t"; t.appendChild(el("span", "dot")); t.appendChild(el("span", null, "This part is still being developed")); document.body.appendChild(t); }
    t.classList.add("on"); clearTimeout(toastTimer); toastTimer = setTimeout(() => t.classList.remove("on"), 3500);
  };
  const pending = (url, status) => (status === 404 || status === 501) && /\/api\//.test(String(url));
  const fetch0 = window.fetch;
  if (fetch0) window.fetch = async (...args) => {
    const res = await fetch0(...args);
    try { if (pending(res.url || (args[0] && args[0].url) || args[0], res.status)) toast(); } catch {}
    return res;
  };
  const open0 = XMLHttpRequest.prototype.open;
  XMLHttpRequest.prototype.open = function (method, url, ...rest) {
    this.addEventListener("load", () => { if (pending(url, this.status)) toast(); });
    return open0.call(this, method, url, ...rest);
  };
  if (document.body) mount(); else document.addEventListener("DOMContentLoaded", mount);
})();
