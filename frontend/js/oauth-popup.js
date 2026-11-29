// Google sign-in popup (served by /api/auth/google/callback): hands the result to the opener on our exact
// origin and closes. A file instead of an inline script, so CSP script-src stays 'self'.
const data = JSON.parse(document.getElementById("oauthResult").textContent);
const { origin, ...msg } = data;
if (window.opener) {
  window.opener.postMessage(msg, origin);
  window.close();
} else if (msg.ok) {
  location.replace("/");
}
