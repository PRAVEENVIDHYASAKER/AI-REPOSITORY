# One-command local start: sets up the SQLite database (shop.db) and runs the app.
# First run creates .venv, installs requirements, writes local.env.ps1 (secrets, git-ignored),
# creates shop.db with demo data. Later runs just start the app.
Set-Location $PSScriptRoot

if (-not (Test-Path .venv)) { python -m venv .venv }
.\.venv\Scripts\python -m pip install -q -r requirements.txt

if (-not (Test-Path local.env.ps1)) {
    $rnd = { -join ((48..57 + 65..90 + 97..122) | Get-Random -Count 24 | ForEach-Object { [char]$_ }) }
    @"
# Local settings. Git-ignored: do not commit or share.
`$env:SECRET_KEY = '$(& $rnd)'
`$env:ADMIN_PASSWORD = '$(& $rnd)'
`$env:ADMIN_EMAIL = 'admin@shop.local'
`$env:SHOP_GSTIN = '29ABCDE1234F1Z5'   # sample GSTIN: replace with the shop's real one
`$env:PAYMENT_MODE = 'simulated'
`$env:SESSION_COOKIE_SECURE = '0'      # plain http on localhost
`$env:PORT = '5050'
"@ | Set-Content local.env.ps1 -Encoding utf8
    Write-Host "Created local.env.ps1 (admin login: admin@shop.local, password inside that file)."
}
. .\local.env.ps1

.\.venv\Scripts\python app.py init-db --seed
Write-Host "Open http://127.0.0.1:5050/"
.\.venv\Scripts\python app.py
