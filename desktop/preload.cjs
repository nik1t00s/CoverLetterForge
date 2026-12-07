const { contextBridge, ipcRenderer } = require("electron");
const api = {};
for (const method of [
  "bootstrap",
  "select",
  "preferences",
  "draft",
  "context",
  "add",
  "remove",
  "clear_library",
  "retry",
  "models",
  "start",
  "queue",
  "legacy",
  "links",
  "chrome",
  "cancel",
  "recover",
])
  api[method] = (params) => ipcRenderer.invoke("api:" + method, params);
api.dirty = (value) => ipcRenderer.invoke("editor:dirty", value);
api.openVacancy = (id) => ipcRenderer.invoke("result:open-vacancy", id);
api.copy = (id, kind) => ipcRenderer.invoke("result:copy", id, kind);
api.export = (id, kind) => ipcRenderer.invoke("result:export", id, kind);
api.onState = (callback) => {
  const listener = (_, value) => callback(value);
  ipcRenderer.on("state:changed", listener);
  return () => ipcRenderer.removeListener("state:changed", listener);
};
api.onError = (callback) => {
  const listener = (_, value) => callback(value);
  ipcRenderer.on("backend:error", listener);
  return () => ipcRenderer.removeListener("backend:error", listener);
};
contextBridge.exposeInMainWorld("coverforge", api);
