// Runs the SCOPE query pipeline in the browser. Python comes from Pyodide,
// code and synthetic data from app.zip, both next to this file.
import { loadPyodide } from "./pyodide/pyodide.mjs";

const ready = (async () => {
  const base = new URL("./", import.meta.url).href;
  const [py, zip] = await Promise.all([
    loadPyodide({ indexURL: base + "pyodide/" }),
    fetch(base + "app.zip").then((r) => {
      if (!r.ok) throw new Error("app.zip: HTTP " + r.status);
      return r.arrayBuffer();
    }),
  ]);
  py.unpackArchive(zip, "zip", { extractDir: "/app" });
  py.runPython(`
import sys
sys.path[:0] = ["/app", "/app/demo", "/app/stubs"]
import browser_api
browser_api.start("/app/data")
`);
  return py.globals.get("browser_api").handle;
})();

self.onmessage = async ({ data: { id, method, path, body } }) => {
  try {
    const handle = await ready;
    self.postMessage({ id, ...JSON.parse(handle(method, path, body ?? "")) });
  } catch (err) {
    self.postMessage({ id, status: 503, body: { detail: String(err) } });
  }
};
