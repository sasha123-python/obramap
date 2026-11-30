// Page entry point. CSP allows only script files from our origin (no inline <script>), so every page loads
// this module and <body data-page="…"> picks the controller.
import { initI18n } from "./i18n.js";

await initI18n();
const page = document.body.dataset.page;

if (page === "index") {
  const [{ initIndexPage, jobsMode }, { prosMode }] = await Promise.all([import("./jobs.js"), import("./contractors.js")]);
  initIndexPage({ modes: [jobsMode, prosMode] });
} else if (page === "contractor") {
  (await import("./contractors.js")).initContractorPage();
} else if (page === "dashboard") {
  (await import("./dashboard.js")).initDashboard();
} else if (page === "messages") {
  (await import("./messages.js")).initMessagesPage();
} else if (page === "admin") {
  (await import("./admin.js")).initAdminPage();
} else if (page === "verify") {
  (await import("./verify.js")).initVerifyPage();
} else if (page === "reset") {
  (await import("./reset.js")).initResetPage();
}
// legal and error pages load ui.js directly (footer + cookie banner)
