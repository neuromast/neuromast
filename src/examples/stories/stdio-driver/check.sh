config=neuromast/data/vectors/fixtures/nm-sim-tray.config.json
uv run neuromast doctor --target "stdio:python -m neuromast.adapters.nm_sim_tray --config $config" \
  --read-ref lens --read-ref tray
