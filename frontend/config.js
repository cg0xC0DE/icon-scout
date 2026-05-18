window.APP_CONFIG = (function() {
  var host = window.location.hostname;
  var NGROK_BASE = "https://overbrutal-semiexclusively-wilhemina.ngrok-free.dev/iconscout-service";
  var AZURE_BASE = "http://20.205.137.121/iconscout-service";

  // Azure VM
  if (host === "20.205.137.121") {
    return { apiBase: AZURE_BASE };
  }
  // ngrok tunnel
  if (host.endsWith(".ngrok-free.dev") || host.endsWith(".ngrok.io")) {
    return { apiBase: NGROK_BASE };
  }
  // Local nginx
  if (host === "localhost" || host === "127.0.0.1") {
    return { apiBase: NGROK_BASE };
  }
  // Fallback
  return { apiBase: NGROK_BASE };
})();
