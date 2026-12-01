# Railway configuration

`.railway/railway.ts` describes the `web` service in Railway's Infrastructure as Code (`railway/iac`). The SDK
is pinned in the root `package.json` (`railway` 3.16.0): `npm install` from the repository root.

## What it holds

- The `web` service: GitHub source `master` (check suites off), Dockerfile build, 1 replica in
  `europe-west4-drams3a`, an 8 CPU / 12 GB limit (as in production; the file said 7 / 8 GB until 1.12.2026), healthcheck `/health` (120 s), restart on failure (5 tries),
  overlap 0 s, draining 30 s, domains `spotx.fun` and `www.spotx.fun` (port 8000).
- The `partylinks-data` volume (50 GB, usage alerts at 80 / 95 / 100 %) mounted at `/app/data`.
- All 32 variables live on 1.12.2026 as `preserve()` (values stay in Railway, never in git), so an apply
  cannot drop one. A variable added on Railway later must be added here too.

## What it does not hold

- The `vpn` service and the `Postgres` service. `vpn` is deployed from its folder with `railway up` (see
  [docs/vpn.md](../docs/vpn.md)).
- Pull again (`railway config pull`) before any apply and read `railway config plan`: the file can fall behind
  production, as its resources and variables did until 1.12.2026.

`railway.json` at the repository root is still in use (restored in `34a045c`: without it Railway built with
Railpack, not the Dockerfile). It holds the same build and deploy values; change both together.

## Commands

```bash
railway config pull     # import the live project into the file
railway config plan     # read-only: what an apply would change
railway config apply    # previews, then asks before changing anything
```

A push does not apply this file. A whole-project apply can delete resources the file omits (the `vpn` and
`Postgres` services are not in it), so always read `railway config plan` first, and never apply in an agent
session without the owner's yes. On Windows the SDK finds the CLI through `$env:_`: in PowerShell first
`$env:_ = "$env:APPDATA\npm\node_modules\@railway\cli\bin\railway.exe"`.
