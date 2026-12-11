# Regional availability testing with a system VPN (ADR 0030)

Use this when you need to see what an origin's robots.txt says to a client in one
country, for example the United States, and you are entitled to use the VPN for that.

The platform never connects, switches or configures a VPN, and it never uses one to get
around a refusal. A geographic block is still reported as a block, and the origin is not
retried from somewhere else.

## Steps (Windows, Turbo VPN or any system VPN)

1. Connect the VPN by hand in its own app (Turbo VPN: open the app and choose a United
   States server). The platform does not do this.
2. Check that the tunnel is seen:

   ```powershell
   uv run robots-intel egress
   ```

   The Turbo VPN adapter is listed as `TAP-Windows Adapter V9`. It should say `up`.
3. Require the tunnel, so that a run sends nothing if the VPN drops. In `.env`, or in the
   environment of the server you start:

   ```
   ROBOTS_INTEL__EGRESS__REQUIRE_TUNNEL=true
   ```

4. Optionally, require the country as well. This needs the egress address, which you
   configure yourself because the platform never looks it up (ADR 0014), and an
   IP-information provider you are authorised to use:

   ```
   ROBOTS_INTEL__EGRESS__REQUIRED_COUNTRY=US
   ROBOTS_INTEL__DIAGNOSTICS__EGRESS_IP=<the VPN's public address, as the VPN app shows it>
   ROBOTS_INTEL__DIAGNOSTICS__IP_INTEL_PROVIDER=http
   ROBOTS_INTEL__DIAGNOSTICS__IP_INTEL_URL_TEMPLATE=https://<provider>/{ip}
   ```

5. Restart `uv run robots-intel serve` and open System in the dashboard. The Egress region
   row must say `verified` before a run can start.
6. Start the run. Its options record the verdict it started with (without the address).

## What happens if the VPN drops

- **Before a run:** the run is refused (`409 egress_not_verified`) and nothing is queued.
- **During a run:** each origin is checked before it is sent. While the tunnel is down,
  origins wait (`egress.retry_seconds`, 60 s by default) and nothing is sent. Reconnect the
  VPN and the run carries on, or cancel the run.

## Limits

- The country check asks about the address you configured, not the live path. If the
  VPN reconnects through another country, the check still reports your configured address.
  Update the address when you change servers.
- Interface detection is Windows only. Elsewhere a required tunnel is never verified.
