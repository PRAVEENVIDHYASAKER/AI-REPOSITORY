# Auto Spares Shop Management System

Flask + SQLite + plain HTML/JS. See `plan.md` for the roadmap.

## Configuration (environment variables)

| Variable | Required | Notes |
|---|---|---|
| `SECRET_KEY` | yes | 16+ random characters. Keep it stable, or sessions break on restart and across workers. |
| `SHOP_GSTIN` | yes | The shop's real 15-character GSTIN. The app refuses to start without it. |
| `ADMIN_PASSWORD` | first `init-db` only | 8+ characters, not a common password. No default admin exists. `ADMIN_EMAIL` is optional. |
| `PAYMENT_MODE` | no | `simulated` enables fake card/UPI payments (dev/demo only). Default `disabled`: only admin cash at the counter works. A real gateway is not integrated yet. |
| `SHOP_DB`, `SHOP_NAME`, `PORT` | no | |
| `RESERVATION_MINUTES` (30), `MAX_PENDING_ORDERS` (3) | no | Unpaid orders expire and release their stock. |
| `SESSION_COOKIE_SECURE` | no | `Secure` cookie is on by default (needs HTTPS; `localhost` is fine). Set `0` only for plain-HTTP testing. `SESSION_HOURS` (8) sets the session lifetime. |
| `TRUST_PROXY` | no | Set `1` only behind exactly one reverse proxy, so the login rate limit sees real client IPs. |

## Run

```powershell
pip install -r requirements.txt
$env:SECRET_KEY = "<long random string>"
$env:SHOP_GSTIN = "<your GSTIN>"
$env:ADMIN_PASSWORD = "<strong password>"
python app.py init-db --seed      # creates/upgrades the database; --seed adds demo parts
python app.py                      # development server
waitress-serve --listen=127.0.0.1:5000 app:app    # production-style server
```

`init-db` is the only thing that creates or migrates tables (it also upgrades the earlier float-rupee
prototype database to integer paise). The server returns 503 until it has been run. Run it once, not per worker.

## Tests

```powershell
python smoke_test.py
```

The rate limiter is in memory and per process; use a shared store if you run several workers.
