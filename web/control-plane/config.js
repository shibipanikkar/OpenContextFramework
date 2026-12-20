// Per-environment config for the Control Plane UI — edit this file
// directly on KOB for each environment, no rebuild needed (zero-build
// static app). API_KEY is a placeholder for real gateway/IdP auth (see
// common/auth.py); leave blank while BACKEND_API_KEY is unset server-side.
window.APP_CONFIG = {
  API_BASE_URL: "http://localhost:9001",
  API_KEY: "",
  CONTROL_PLANE_TITLE: "OCF Control Plane",
};
