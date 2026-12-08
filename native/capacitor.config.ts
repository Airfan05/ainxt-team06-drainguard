import type { CapacitorConfig } from "@capacitor/cli";

// The Android shell loads the running dashboard, the same page the browser and
// the Windows shell use. Set DRAINGUARD_APP_URL at build time to change it.
const appUrl = process.env.DRAINGUARD_APP_URL || "http://192.168.0.5:3001";

const config: CapacitorConfig = {
  appId: "my.ainxt.drainguard",
  appName: "DrainGuard",
  webDir: "www",
  server: {
    url: appUrl,
    cleartext: true,
  },
};

export default config;
