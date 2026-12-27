// Answers the interface's /api requests from the worker instead of a server.
{
  const worker = new Worker(new URL("./worker.mjs", document.baseURI), { type: "module" });
  const open = new Map();
  let next = 0;
  worker.onmessage = ({ data }) => {
    document.getElementById("demo-loading")?.remove();
    open.get(data.id)?.(data);
    open.delete(data.id);
  };
  worker.onerror = (e) => {
    const note = document.getElementById("demo-loading");
    if (note) note.textContent = "The demo could not start in this browser. " + (e.message ?? "");
  };
  const network = window.fetch.bind(window);
  window.fetch = (input, init = {}) => {
    const url = typeof input === "string" ? input : input.url;
    if (!url.startsWith("/api/")) return network(input, init);
    return new Promise((resolve, reject) => {
      const id = next++;
      const abort = () => { open.delete(id); reject(new DOMException("Aborted", "AbortError")); };
      if (init.signal?.aborted) return abort();
      init.signal?.addEventListener("abort", abort, { once: true });
      open.set(id, ({ status, body }) => resolve(new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } })));
      worker.postMessage({ id, method: init.method ?? "GET", path: url.slice(4), body: init.body });
    });
  };
}
