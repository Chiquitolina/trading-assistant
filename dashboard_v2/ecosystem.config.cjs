module.exports = { apps: [{
  name: "quant-dashboard-v2",
  cwd: "/home/multiservices-1m/dashboard_v2",
  script: "/home/multiservices-1m/dashboard_v2/.venv/bin/python",
  args: "-m streamlit run app.py --server.address 127.0.0.1 --server.port 8513 --server.headless true",
  interpreter: "none",
  autorestart: true,
  max_memory_restart: "900M",
  env: { TZ: "America/Argentina/Buenos_Aires", PYTHONUNBUFFERED: "1" }
}] };
