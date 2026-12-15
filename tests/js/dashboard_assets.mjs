// Serve only the dashboard's own scripts and stylesheet. Calling tests still
// own their origin checks, fake endpoints and assertions about page errors.
import {readFileSync} from "node:fs";

export function dashboardAsset(path) {
  if (!/^\/dashboard\/(?:qrcode\.js|workbench\.(?:css|js)|evidence\.js|channel-history\.js|connected-library\.js)$/.test(path)) {
    return null;
  }
  const url = new URL("../../assets" + path, import.meta.url);
  return {contentType: path.endsWith(".css") ? "text/css" : "application/javascript",
          body: readFileSync(url)};
}
